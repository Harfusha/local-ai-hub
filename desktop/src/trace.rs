//! Retained trace projections and the separate sanitized export/technical policy.
//! The local trace workspace presents captured model content literally.
use serde_json::{Map, Value};

fn sensitive(key: &str) -> bool {
    let compact: String = key
        .chars()
        .filter(|c| c.is_ascii_alphanumeric())
        .flat_map(char::to_lowercase)
        .collect();
    [
        "password",
        "passwd",
        "secret",
        "apikey",
        "apitoken",
        "accesstoken",
        "refreshtoken",
        "authorization",
        "cookie",
        "privatekey",
        "clientsecret",
        "sessiontoken",
        "credential",
        "bearer",
    ]
    .iter()
    .any(|word| compact.contains(*word))
}

fn sanitize_text(text: &str) -> String {
    let lower = text.to_ascii_lowercase();
    if lower.contains("-----begin")
        && (lower.contains("private key") || lower.contains("certificate"))
    {
        return "[redacted PEM material]".into();
    }
    if lower.contains("authorization:")
        || lower.contains("bearer ")
        || lower.contains("cookie:")
        || lower.contains("set-cookie:")
        || lower.contains("password=")
        || lower.contains("api_key=")
        || lower.contains("token=")
        || lower.contains("secret=")
    {
        return "[redacted potential credentials]".into();
    }
    text.to_owned()
}

pub fn sanitize(value: &Value) -> Value {
    match value {
        Value::Object(fields) => Value::Object(
            fields
                .iter()
                .map(|(key, value)| {
                    (
                        key.clone(),
                        if sensitive(key) {
                            Value::String("[redacted]".into())
                        } else {
                            sanitize(value)
                        },
                    )
                })
                .collect::<Map<_, _>>(),
        ),
        Value::Array(items) => Value::Array(items.iter().map(sanitize).collect()),
        Value::String(text) => {
            let trimmed = text.trim_start();
            if trimmed.starts_with('{') || trimmed.starts_with('[') {
                if let Ok(parsed @ (Value::Object(_) | Value::Array(_))) =
                    serde_json::from_str::<Value>(text)
                {
                    let safe = sanitize(&parsed);
                    if safe != parsed {
                        return Value::String(safe.to_string());
                    }
                }
            }
            Value::String(sanitize_text(text))
        }
        _ => value.clone(),
    }
}

pub fn capture_state(value: Option<&Value>, explicit: &str) -> &'static str {
    let explicit = explicit.to_ascii_lowercase();
    if explicit.contains("redact") || value.and_then(Value::as_str) == Some("<redacted>") {
        "Redacted"
    } else if explicit.contains("not_captured")
        || explicit.contains("missing")
        || explicit.contains("unavailable")
    {
        "Not captured"
    } else if explicit.contains("empty") {
        "Empty"
    } else {
        match value {
            None | Some(Value::Null) => "Not captured",
            Some(Value::String(s)) if s.is_empty() => "Empty",
            Some(Value::Array(a)) if a.is_empty() => "Empty",
            Some(Value::Object(o)) if o.is_empty() => "Empty",
            _ => "Produced",
        }
    }
}

fn recorded(value: Option<&Value>) -> Option<&Value> {
    value.filter(|v| capture_state(Some(v), "") == "Produced")
}

pub(super) fn output_recorded(value: Option<&Value>) -> Option<&Value> {
    recorded(value).filter(|value| {
        value.as_object().is_none_or(|fields| {
            fields.is_empty()
                || !fields.keys().all(|key| {
                    matches!(
                        key.as_str(),
                        "http_status_code" | "server_write_status" | "client_delivery"
                    )
                })
        })
    })
}

pub fn retry_attempt_label(event: &Value) -> Option<String> {
    if event.get("event_type")?.as_str()? != "retry" {
        return None;
    }
    let payload = event.get("payload").unwrap_or(event);
    Some(format!(
        "Retry · attempt {}",
        payload.get("attempts")?.as_u64()?
    ))
}

fn first_event_value<'a>(events: &'a [Value], keys: &[&str]) -> Option<&'a Value> {
    events.iter().find_map(|event| {
        let payload = event.get("payload").unwrap_or(event);
        keys.iter().find_map(|key| {
            if *key == "response" {
                output_recorded(payload.get(*key))
            } else {
                recorded(payload.get(*key))
            }
        })
    })
}

pub struct Trace<'a> {
    pub session: &'a Value,
    pub events: &'a [Value],
    pub input: Option<&'a Value>,
    pub output: Option<&'a Value>,
    pub thinking: Option<&'a Value>,
}

pub fn trace(value: &Value) -> Option<Trace<'_>> {
    let session = value.get("session")?;
    let events = value
        .get("events")
        .and_then(Value::as_array)
        .map(Vec::as_slice)
        .unwrap_or(&[]);
    let input = first_event_value(
        events,
        &["prompt", "messages", "input", "arguments", "query"],
    )
    .or_else(|| recorded(session.get("effective_payload")))
    .or_else(|| recorded(session.get("request")))
    .or_else(|| first_event_value(events, &["request", "request_body", "payload"]));
    let output = recorded(session.get("output"))
        .or_else(|| recorded(session.pointer("/response/text")))
        .or_else(|| recorded(session.pointer("/response/message/content")))
        .or_else(|| output_recorded(session.get("response")))
        .or_else(|| {
            first_event_value(
                events,
                &[
                    "output",
                    "output_text",
                    "generated_text",
                    "result",
                    "response",
                ],
            )
        });
    Some(Trace {
        session,
        events,
        input,
        output,
        thinking: recorded(session.get("thinking")),
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    #[test]
    fn redacts_nested_credentials_without_mutating_raw() {
        let raw = json!({"nested":{"apiKey":"secret-value","Cookie":"a=b","prompt":"review code","private_key":"secret"},"count":0});
        let safe = sanitize(&raw);
        assert_eq!(safe["nested"]["apiKey"], "[redacted]");
        assert_eq!(safe["nested"]["Cookie"], "[redacted]");
        assert_eq!(safe["nested"]["private_key"], "[redacted]");
        assert_eq!(safe["nested"]["prompt"], "review code");
        assert_eq!(safe["count"], 0);
        assert_eq!(raw["nested"]["apiKey"], "secret-value");
    }
    #[test]
    fn capture_states_distinguish_empty_missing_redacted_and_false() {
        assert_eq!(capture_state(None, ""), "Not captured");
        assert_eq!(capture_state(Some(&json!([])), ""), "Empty");
        assert_eq!(capture_state(Some(&json!(false)), ""), "Produced");
        assert_eq!(capture_state(Some(&json!("<redacted>")), ""), "Redacted");
    }

    #[test]
    fn retry_events_show_recorded_attempt_count_only() {
        assert_eq!(
            retry_attempt_label(&json!({"event_type":"retry","payload":{"attempts":2}})),
            Some("Retry · attempt 2".into())
        );
        assert_eq!(
            retry_attempt_label(&json!({"event_type":"retry","payload":{}})),
            None
        );
        assert_eq!(
            retry_attempt_label(&json!({"event_type":"retry","payload":{"attempts":"unknown"}})),
            None
        );
        assert_eq!(
            retry_attempt_label(&json!({"event_type":"completed","payload":{"attempts":2}})),
            None
        );
    }
    #[test]
    fn primary_model_input_and_output_keep_structured_payloads() {
        let raw = json!({"session":{"request":{"wrapper":true},"output":{"findings":[{"severity":"high"}]}},
            "events":[{"event_type":"model_request","payload":{"prompt":"review"}}]});
        let projection = trace(&raw).unwrap();
        assert_eq!(projection.input, Some(&json!("review")));
        assert_eq!(
            projection.output.unwrap()["findings"][0]["severity"],
            "high"
        );
        assert_eq!(projection.events.len(), 1);
    }

    #[test]
    fn response_transport_metadata_is_not_fallback_output() {
        for metadata in [
            json!({"http_status_code":503}),
            json!({"server_write_status":"failed"}),
            json!({"client_delivery":"unconfirmed"}),
            json!({"http_status_code":503,"client_delivery":"unconfirmed"}),
        ] {
            let raw = json!({"session":{"response":metadata.clone()}});
            let projection = trace(&raw).unwrap();
            assert_eq!(projection.output, None);
            assert_eq!(projection.session["response"], metadata);
        }

        let event_response = json!({"session":{},"events":[
            {"payload":{"response":{"http_status_code":503}}},
            {"payload":{"result":{"body":{"accepted":false,"count":0}}}}
        ]});
        let projection = trace(&event_response).unwrap();
        assert_eq!(projection.output.unwrap()["body"]["accepted"], false);
        assert_eq!(projection.output.unwrap()["body"]["count"], 0);
        assert_eq!(projection.events[0]["payload"]["response"]["http_status_code"], 503);
    }

    #[test]
    fn explicit_output_and_message_payloads_keep_transport_shaped_json() {
        let explicit_output = json!({"session":{"output":{"http_status_code":503}}});
        assert_eq!(
            trace(&explicit_output).unwrap().output,
            Some(&json!({"http_status_code":503}))
        );

        let response_text = json!({"session":{"response":{"text":{"client_delivery":"unconfirmed"}}}});
        assert_eq!(
            trace(&response_text).unwrap().output,
            Some(&json!({"client_delivery":"unconfirmed"}))
        );

        let response_message = json!({"session":{"response":{"message":{"content":{"http_status_code":503}}}}});
        assert_eq!(
            trace(&response_message).unwrap().output,
            Some(&json!({"http_status_code":503}))
        );

        let explicit_event_output = json!({"session":{},"events":[
            {"payload":{"output":{"server_write_status":"failed"}}}
        ]});
        assert_eq!(
            trace(&explicit_event_output).unwrap().output,
            Some(&json!({"server_write_status":"failed"}))
        );

        for scalar in [json!(false), json!(0)] {
            let raw = json!({"session":{},"events":[{"payload":{"output":scalar.clone()}}]});
            assert_eq!(trace(&raw).unwrap().output, Some(&scalar));
        }
    }

    #[test]
    fn embedded_credential_headers_are_not_primary_text() {
        assert!(!sanitize(&json!("Authorization: Bearer example-secret"))
            .to_string()
            .contains("example-secret"));
    }

    #[test]
    fn serialized_json_credentials_are_redacted_in_primary_text() {
        let raw = json!(r#"{"apiKey":"example-secret","prompt":"review code"}"#);
        let safe = sanitize(&raw);
        let safe_json: Value = serde_json::from_str(safe.as_str().unwrap()).unwrap();
        assert_eq!(safe_json["apiKey"], "[redacted]");
        assert_eq!(safe_json["prompt"], "review code");
        assert!(!safe.to_string().contains("example-secret"));
        assert_eq!(
            raw.as_str().unwrap(),
            r#"{"apiKey":"example-secret","prompt":"review code"}"#
        );
    }

    #[test]
    fn ordinary_trace_text_is_preserved() {
        let raw = json!("Ordinary trace output stays readable.");
        assert_eq!(sanitize(&raw), raw);
    }
}
