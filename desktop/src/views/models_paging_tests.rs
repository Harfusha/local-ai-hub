use super::workspace_page_bounds;

#[test]
fn workspace_pages_handle_empty_last_and_stale_offsets() {
    assert_eq!(workspace_page_bounds(0, 0, 0), (0, 0));
    assert_eq!(workspace_page_bounds(200, 0, 250), (0, 0));
    assert_eq!(workspace_page_bounds(200, 50, 250), (201, 250));
    assert_eq!(workspace_page_bounds(300, 0, 250), (0, 0));
}
