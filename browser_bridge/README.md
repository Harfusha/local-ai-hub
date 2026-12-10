# Local AI Hub current-tab bridge

This Chromium extension captures the active tab after the user opens the popup,
chooses a privacy mode and clicks Capture. It supplies evidence for review; it
does not navigate, click page controls or log in on the user's behalf. Interactive
automation is a separate capability described in
[browser and desktop automation](../docs/BROWSER_AUTOMATION.md).

Load this directory as an unpacked extension and add its exact
`chrome-extension://<extension-id>` origin to `browser_bridge.allowed_origins`
in the Hub configuration. The default list is empty. Hub API tokens are not
supported; configuring a token does not replace the extension-origin check.
The manifest permits only the local Hub endpoints on port 11435, and the bundled
transport sends to `http://127.0.0.1:11435`. Use that API port with this bundle;
changing only the Hub port leaves the extension pointing at the old endpoint.
The optional HTTP MCP listener on port 11436 is a different protocol and cannot
serve these captures.

## Use the popup

1. Open the page you want to review, then open the Local AI Hub extension.
2. Keep **Recommended · Privacy redacted** for a normal review. The live summary
   explains what the selected mode stores.
3. Accept the local-storage notice and choose whether likely sensitive origins
   should be blocked. Select **Capture page**; the result and bundle ID appear
   below the actions.
4. Inspect the artifact before exporting it. **Delete this capture** removes the
   stored bundle and unshared evidence; it cannot remove copies already exported.

Choose **Screenshot only** when visual evidence is enough. Choose **Full local
capture** only when DOM and accessibility details are needed; it stores
unredacted page content and asks for a separate acknowledgement each time.

## Capture modes

| Mode | Evidence |
| --- | --- |
| `privacy_redacted` (default) | Masks form fields and recognized credential/email patterns in page evidence and the screenshot. Detection is incomplete; inspect before sharing. |
| `screenshot_only` | Screenshot and limited page metadata, without DOM, accessibility, styles or resource references. |
| `full_local_capture` | Unredacted page evidence, with a separate acknowledgement for each capture. |

The general local-storage notice is remembered after acceptance; the full-capture
acknowledgement is not a permanent grant. The sensitive-origin block is enabled
by default and can be changed in the popup. The extension does not request cookie
or network-request interception permissions. Captured page content can still
contain sensitive information, especially in full capture mode.

Each transfer uses a short-lived, one-use capability bound to the exact origin,
tab and window. Tab switches or same-tab navigation during capture abort with
explicit target/timeout errors. Password input values are cleared on the cloned
DOM snapshot, leaving the page unchanged. The popup can delete its last stored
capture; copies already exported elsewhere are outside that operation.

Source contracts: [manifest](manifest.json), [popup](popup.js),
[capture transport](background.js), [page extraction](capture.js), and
[Hub capability handling](../src/local_ai_hub/browser_bridge.py).
