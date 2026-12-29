from iclearbook import browser


def test_admin_opens_in_app_window_for_chrome_and_edge():
    assert browser.app_args("chrome", "c.exe", "http://127.0.0.1:5000/")[:2] == ["c.exe", "--app=http://127.0.0.1:5000/"]
    assert browser.app_args("edge", "e.exe", "http://x/")[1] == "--app=http://x/"
    assert browser.app_args("firefox", "f.exe", "http://x/") == ["f.exe", "http://x/"]
