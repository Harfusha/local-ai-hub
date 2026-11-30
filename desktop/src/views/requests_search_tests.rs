use super::TRACE_SEARCH_SCOPE_NOTICE;

#[test]
fn trace_search_explains_full_filtering_before_paging() {
    assert!(TRACE_SEARCH_SCOPE_NOTICE.contains("full retained set before paging"));
    assert!(TRACE_SEARCH_SCOPE_NOTICE.contains("request ID and other filters"));
}
