from pathlib import Path


def test_matrix_publish_dependencies_precede_first_effect():
    source = (Path(__file__).resolve().parents[1] / "frontend/matrix/matrix-publish.jsx").read_text()
    first_effect = source.index("useEffect(() => {\n    if (videoOnlyPlatform")

    for declaration in (
        "const selectedAccounts",
        "const selectedPlatforms",
        "const draftOnly",
        "const wechatSelected",
        "const effectivePublishAction",
        "const crawlerSelectedCount",
    ):
        assert source.count(declaration) == 1
        assert source.index(declaration) < first_effect
