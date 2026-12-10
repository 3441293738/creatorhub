from pathlib import Path


def test_matrix_publish_dependencies_precede_first_effect():
    source = (Path(__file__).resolve().parents[1] / "frontend/matrix/matrix-publish.jsx").read_text()
    first_effect = source.index("useEffect(() => {\n    if (videoOnlyPlatform")

    for declaration in (
        "const selectedAccounts",
        "const selectedPlatforms",
        "const imagesOnly",
        "const wechatSelected",
        "const effectivePublishAction",
        "const crawlerSelectedCount",
    ):
        assert source.count(declaration) == 1
        assert source.index(declaration) < first_effect


def test_wechat_publish_action_is_not_forced_to_draft_in_frontend():
    matrix_source = (Path(__file__).resolve().parents[1] / "frontend/matrix/matrix-publish.jsx").read_text()
    app_source = (Path(__file__).resolve().parents[1] / "frontend/app/15-publish-repost.js").read_text()

    assert "const effectivePublishAction = publishAction;" in matrix_source
    assert 'if (wechatSelected) setPublishAction("draft")' not in matrix_source
    assert '{ value: "publish", label: "直接发布作品", icon: "send" }' in matrix_source
    assert 'REPOST_TARGET === "wechat_mp" ? "draft"' not in app_source
    assert 'isMp ? "draft"' not in app_source
    assert "绝不群发" not in app_source
    assert 'task.platform === "wechat_mp" ? 20' in app_source
    assert "isMp ? 20" in app_source
    assert '<option value="publish">直接发布作品</option>' in app_source
