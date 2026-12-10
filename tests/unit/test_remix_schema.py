import pytest
from pydantic import ValidationError

from app.remix.schema import (
    ASPECT_DIMENSIONS,
    BrandKit,
    CanvasSpec,
    RemixPatch,
    RemixPatchOp,
    RemixSpec,
    SceneVisualSpec,
    SubtitlesSpec,
    _clean_hex_color,
    _set_nested_value,
    apply_remix_patch,
)


@pytest.mark.unit
def test_canvas_spec_normalizes_color_and_dimensions():
    spec = CanvasSpec(bg_color="ff0000", width=361, height=1919)
    assert spec.bg_color == "#FF0000"
    assert spec.width == 362
    assert spec.height == 1920
    assert spec.width % 2 == 0
    assert spec.height % 2 == 0


@pytest.mark.unit
def test_canvas_spec_rejects_out_of_range_dimensions():
    with pytest.raises(ValidationError):
        CanvasSpec(width=100)
    with pytest.raises(ValidationError):
        CanvasSpec(width=5000)


@pytest.mark.unit
def test_invalid_color_raises():
    with pytest.raises(ValidationError):
        CanvasSpec(bg_color="not-a-color")


@pytest.mark.unit
def test_unknown_safe_zone_falls_back_to_generic():
    assert CanvasSpec(safe_zone="unknown-zone").safe_zone == "generic"


@pytest.mark.unit
def test_clean_hex_color_blank_uses_fallback():
    assert _clean_hex_color("") == "#141413"
    assert _clean_hex_color("   ") == "#141413"
    assert CanvasSpec(bg_color="").bg_color == "#141413"


@pytest.mark.unit
def test_scene_visual_extends_invalid_span():
    visual = SceneVisualSpec(start_sec=5.0, end_sec=5.0)
    assert visual.end_sec == 8.0


@pytest.mark.unit
def test_subtitles_keywords_deduped_and_truncated():
    long_kw = "k" * 40
    spec = SubtitlesSpec(highlight_keywords=["热点", "热点", "", "  a  ", long_kw])
    assert spec.highlight_keywords == ["热点", "a", "k" * 32]


@pytest.mark.unit
def test_brand_kit_blank_colors_use_fallbacks():
    kit = BrandKit(
        id="k1", name="Kit", bg_color="", primary_color="", highlight_color=""
    )
    assert (kit.bg_color, kit.primary_color, kit.highlight_color) == (
        "#141413",
        "#FAFAF8",
        "#ECC268",
    )


@pytest.mark.unit
def test_remix_spec_dedupes_scene_ids_and_hashes():
    spec = RemixSpec.model_validate(
        {"scenes": [{"id": "dup"}, {"id": "dup"}, {"id": "dup"}]}
    )
    assert [s.id for s in spec.scenes] == ["dup", "dup_2", "dup_3"]
    digest = spec.compute_spec_hash()
    assert digest == spec.compute_spec_hash()
    assert len(digest) == 64


def _spec_with_two_scenes() -> RemixSpec:
    return RemixSpec.model_validate(
        {"scenes": [{"id": "s1", "label": "a"}, {"id": "s2", "label": "b"}]}
    )


@pytest.mark.unit
def test_remix_patch_set_and_nested_value():
    spec = RemixSpec()
    out = apply_remix_patch(
        spec, RemixPatch(ops=[RemixPatchOp(op="set", path="project_title", value="T")])
    )
    assert out.project_title == "T"

    out = apply_remix_patch(
        spec,
        RemixPatch(ops=[RemixPatchOp(op="set", path="canvas.aspect", value="1:1")]),
    )
    assert out.canvas.aspect == "1:1"
    assert (out.canvas.width, out.canvas.height) == ASPECT_DIMENSIONS["1:1"]

    with pytest.raises(ValueError):
        apply_remix_patch(
            spec, RemixPatch(ops=[RemixPatchOp(op="set", path="version", value="x")])
        )
    with pytest.raises(ValueError):
        apply_remix_patch(
            spec,
            RemixPatch(ops=[RemixPatchOp(op="set", path="a.b.c.d.e", value=1)]),
        )
    with pytest.raises(ValueError):
        apply_remix_patch(
            spec,
            RemixPatch(
                ops=[RemixPatchOp(op="set", path="canvas.nested.missing", value=1)]
            ),
        )

    target = {"a": [{"b": 1}], "n": 1}
    _set_nested_value(target, "a.0.b", 2)
    assert target["a"][0]["b"] == 2
    with pytest.raises(ValueError):
        _set_nested_value(target, "n.b", 1)
    with pytest.raises(ValueError):
        _set_nested_value(target, "", 1)


@pytest.mark.unit
def test_remix_patch_scene_operations():
    spec = _spec_with_two_scenes()

    out = apply_remix_patch(
        spec,
        RemixPatch(
            ops=[RemixPatchOp(op="update_scene", scene_id="s1", patch={"label": "z"})]
        ),
    )
    assert [(s.id, s.label) for s in out.scenes] == [("s1", "z"), ("s2", "b")]

    out = apply_remix_patch(
        spec,
        RemixPatch(
            ops=[RemixPatchOp(op="update_scene", scene_id="*", patch={"label": "w"})]
        ),
    )
    assert [s.label for s in out.scenes] == ["w", "w"]

    # 目标不存在且不是通配符时保持原样
    out = apply_remix_patch(
        spec,
        RemixPatch(
            ops=[RemixPatchOp(op="update_scene", scene_id="missing", patch={"label": "x"})]
        ),
    )
    assert [s.label for s in out.scenes] == ["a", "b"]

    out = apply_remix_patch(
        spec, RemixPatch(ops=[RemixPatchOp(op="reorder_scenes", order=["s2"])])
    )
    assert [s.id for s in out.scenes] == ["s2", "s1"]

    out = apply_remix_patch(
        spec,
        RemixPatch(
            ops=[
                RemixPatchOp(op="add_scene", scene={"id": "s3"}, after_scene_id="s1")
            ]
        ),
    )
    assert [s.id for s in out.scenes] == ["s1", "s3", "s2"]

    out = apply_remix_patch(
        spec,
        RemixPatch(ops=[RemixPatchOp(op="add_scene", scene={"id": "s4"})]),
    )
    assert [s.id for s in out.scenes] == ["s1", "s2", "s4"]

    out = apply_remix_patch(
        spec,
        RemixPatch(ops=[RemixPatchOp(op="delete_scene", scene_id="s1")]),
    )
    assert [s.id for s in out.scenes] == ["s2"]

    one = RemixSpec.model_validate({"scenes": [{"id": "only"}]})
    out = apply_remix_patch(
        one, RemixPatch(ops=[RemixPatchOp(op="delete_scene", scene_id="only")])
    )
    assert [s.id for s in out.scenes] == ["only"]


@pytest.mark.unit
def test_remix_patch_ignores_scene_id_and_unknown_anchor():
    spec = _spec_with_two_scenes()
    out = apply_remix_patch(
        spec,
        RemixPatch(
            ops=[
                RemixPatchOp(
                    op="update_scene", scene_id="s1", patch={"id": "x", "label": "z"}
                )
            ]
        ),
    )
    assert [(s.id, s.label) for s in out.scenes] == [("s1", "z"), ("s2", "b")]

    out = apply_remix_patch(
        spec,
        RemixPatch(
            ops=[
                RemixPatchOp(
                    op="add_scene", scene={"id": "s9"}, after_scene_id="missing"
                )
            ]
        ),
    )
    assert [s.id for s in out.scenes] == ["s1", "s2", "s9"]


@pytest.mark.unit
def test_remix_patch_reorder_skips_unknown_and_duplicate_ids():
    spec = _spec_with_two_scenes()
    out = apply_remix_patch(
        spec,
        RemixPatch(
            ops=[RemixPatchOp(op="reorder_scenes", order=["missing", "s2", "s2"])]
        ),
    )
    assert [s.id for s in out.scenes] == ["s2", "s1"]


@pytest.mark.unit
def test_remix_patch_noop_ops_keep_spec():
    spec = _spec_with_two_scenes()
    out = apply_remix_patch(
        spec, RemixPatch(ops=[RemixPatchOp(op="add_scene", scene=None)])
    )
    assert [s.id for s in out.scenes] == ["s1", "s2"]

    full = RemixSpec.model_validate(
        {"scenes": [{"id": f"s{index}"} for index in range(80)]}
    )
    out = apply_remix_patch(
        full,
        RemixPatch(ops=[RemixPatchOp(op="add_scene", scene={"id": "extra"})]),
    )
    assert len(out.scenes) == 80
    assert "extra" not in [s.id for s in out.scenes]


@pytest.mark.unit
def test_set_nested_value_rejects_out_of_range_list_index():
    with pytest.raises(ValueError):
        _set_nested_value({"a": [{"b": 1}]}, "a.9.b", 2)
