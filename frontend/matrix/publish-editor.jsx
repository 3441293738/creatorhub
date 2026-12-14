import React, { useId, useState } from "react";
import { DateTimePicker, SelectBox } from "../ui/primitives";
import { PF_MAP, publishTitleUsage } from "./constants";
import { visibilityText } from "./publish-preflight";

const fieldSpecs = [
  ["title", "标题", 2200, "输入作品标题"],
  ["desc", "正文", 4000, "输入正文文案"],
  ["topics", "话题", 300, "用逗号分隔，无需加 #"],
];
const modes = [
  { value: "local", label: "仅存本地草稿", icon: "edit" },
  { value: "draft", label: "暂存到平台草稿箱", icon: "edit" },
  { value: "publish", label: "入队发布", icon: "send" },
];

function VisibilityField({ platform, value, choices, onChange, disabled }) {
  const options = choices?.[platform] || [];
  const fixed = options.length === 1;
  const label = key => fixed && key === "public" ? "沿用平台或账号设置" : visibilityText[key];
  const invalid = !options.includes(value);
  if (!onChange || (fixed && !invalid)) return <small>可见范围：{label(value)}</small>;
  return <div className="pub-edit-field">
    <span>可见范围</span>
    {invalid && !!options.length && <small data-level="blocked">不支持「{visibilityText[value]}」，请重新选择</small>}
    <SelectBox full ariaLabel="可见范围" value={invalid ? "" : value} disabled={disabled || !options.length}
      onChange={onChange} options={options.map(key => ({ value: key, label: label(key) }))} />
  </div>;
}

function pickerDate(value) {
  if (!value) return "";
  if (!/(Z|[+-]\d\d:\d\d)$/i.test(value)) return value.replace(" ", "T");
  const d = new Date(value);
  if (!Number.isFinite(d.getTime())) return "";
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
}

export function PublishDelivery({ step, onEdit, disabled, idPrefix, choices }) {
  const matrix = Array.isArray(step.account_ids) && step.kind !== "create_publish";
  const mode = step.save_as_draft ? "local" : step.publish_action;
  const when = step.scheduled_at;
  const accountTime = when && !/(Z|[+-]\d\d:\d\d)$/i.test(when);
  const pickerId = idPrefix === "mx-pub" ? "mx-pub-when" : idPrefix + "-when";
  return <div className="pub-edit pub-delivery">
    <div className="pub-edit-pair">
      <div className="pub-edit-field">
        <label htmlFor={idPrefix + "-mode"}>发送方式</label>
        <SelectBox full id={idPrefix + "-mode"} ariaLabel="发送方式" value={mode} disabled={disabled}
          options={modes} onChange={value => onEdit(value === "local"
            ? { save_as_draft: true }
            : { save_as_draft: false, publish_action: value })} />
      </div>
      {matrix ? <div className="pub-edit-field">
        <label htmlFor={idPrefix + "-stagger"}>错峰间隔（分钟）</label>
        <input type="number" id={idPrefix + "-stagger"} min="0" max="1440" step="1" disabled={disabled}
          value={step.stagger_minutes ?? 0}
          onChange={e => onEdit({ stagger_minutes: Math.min(1440, Math.max(0, Math.trunc(Number(e.target.value) || 0))) })} />
      </div> : <VisibilityField platform={step.platform} value={step.visibility || "public"} choices={choices}
        onChange={visibility => onEdit({ visibility })} disabled={disabled} />}
    </div>
    {mode === "local" && <small>后续入队时：{step.publish_action === "draft" ? "存入平台草稿箱" : "正式发布"}</small>}
    <div className="pub-edit-field">
      <div className="pub-edit-line">
        <label htmlFor={pickerId}>预约时间 · {accountTime ? "原计划按账号时区，修改后按本机时区" : "本机时区"}</label>
        {when && <button type="button" disabled={disabled} className="ghost sm" onClick={() => onEdit({ scheduled_at: null })}>清空预约</button>}
      </div>
      <DateTimePicker id={pickerId} ariaLabel="基准起始发布时间" value={pickerDate(when)} disabled={disabled}
        placeholder={mode === "local" ? "未设置 · 仅保存，不自动发布" : "留空则尽快执行"}
        onChange={value => onEdit({ scheduled_at: value ? new Date(value).toISOString() : null })} />
      {mode === "local" && when && <small>排期随草稿保存，不会自动入队。</small>}
    </div>
  </div>;
}

// A null platform value inherits the common copy. An explicit empty string
// deliberately clears only this platform's field.
export function PublishFields({ step, platform, override, disabled, onEdit, idPrefix }) {
  const id = useId();
  const label = override ? PF_MAP[platform]?.name || platform : platform ? "" : "通用";
  const usage = publishTitleUsage(platform, override?.title ?? step.title, (override || step).tw_options?.long_text);
  return <div className="pub-edit pub-copy">
    {fieldSpecs.map(([key, field, max, placeholder]) => {
      const value = override?.[key] ?? step[key] ?? "";
      const custom = override?.[key] != null;
      const fieldId = (idPrefix || id) + "-" + key;
      const Control = key === "desc" ? "textarea" : "input";
      return <div key={key} className="pub-edit-field">
        <div className="pub-edit-line">
          <label htmlFor={fieldId}>{label}{field}{override && <small> · {custom ? "独立" : "通用"}</small>}</label>
          {key === "title" && platform && <small data-level={usage.over ? "warn" : undefined}>
            {platform === "rednote" ? "权重 " : ""}{usage.used} / {usage.cap}
          </small>}
          {custom && onEdit && <button type="button" className="ghost sm" disabled={disabled}
            onClick={() => onEdit({ [key]: null })}>恢复通用{field}</button>}
        </div>
        {onEdit ? <Control id={fieldId} value={value} disabled={disabled} placeholder={placeholder} maxLength={max}
          rows={key === "desc" ? 3 : undefined} onChange={e => onEdit({ [key]: e.target.value })} />
          : <div className="pub-copy-text">{value || "（空）"}</div>}
        {key === "title" && usage.over && <small data-level="warn">{platform === "twitter" ? "超出推文长度，请精简文案" : "截短后标题：" + usage.preview}</small>}
      </div>;
    })}
  </div>;
}

export function PlatformCopy({ step, targets, choices, edited, onEdit, disabled, renderExtra }) {
  const [current, setCurrent] = useState("");
  const groups = new Map();
  for (const id of step.account_ids) {
    const target = targets?.[id];
    if (!target) continue;
    if (!groups.has(target.platform)) groups.set(target.platform, []);
    groups.get(target.platform).push((target.name || "账号") + " (#" + id + ")");
  }
  const platforms = [...groups.keys()];
  if (!platforms.length) return null;
  const active = groups.has(current) ? current : platforms[0];
  const fieldsFor = pf => ({ ...step.platform_overrides?.[pf], ...edited?.[pf] });
  const custom = pf => fieldSpecs.some(([key]) => fieldsFor(pf)[key] != null);
  return <div className="pub-edit pub-platform">
    <strong>各平台实际文案</strong>
    {onEdit && <small>修改后仅对该平台生效。留空表示该平台不填此项。</small>}
    {onEdit && platforms.length > 1 && <div className="pub-platform-picks" role="group" aria-label="切换编辑平台">
      {platforms.map(pf => <button type="button" key={pf} disabled={disabled} className="ghost sm"
        aria-pressed={active === pf} onClick={() => setCurrent(pf)}>
        {PF_MAP[pf]?.name || pf} · {groups.get(pf).length}{custom(pf) || fieldsFor(pf).visibility != null ? " 已改" : ""}
      </button>)}
    </div>}
    {(onEdit ? [active] : platforms).map(pf => {
      const override = fieldsFor(pf);
      const update = patch => onEdit({ ...edited, [pf]: { ...edited?.[pf], ...patch } });
      return <section key={pf} className="pub-platform-item">
        <div className="pub-edit-line">
          <b className="mx-mini-pf inline" style={{ "--pf-c": PF_MAP[pf]?.color }}>{PF_MAP[pf]?.name || pf}</b>
          {custom(pf) && onEdit ? <button type="button" className="ghost sm" disabled={disabled}
            onClick={() => update({ title: null, desc: null, topics: null })}>沿用通用文案</button> :
            <small>{custom(pf) ? "独立文案" : "跟随通用文案"}</small>}
        </div>
        <small className="pub-edit-targets">{groups.get(pf).join("、")}</small>
        <PublishFields step={step} platform={pf} override={override} disabled={disabled} onEdit={onEdit ? update : null} />
        <VisibilityField platform={pf} value={override.visibility ?? step.visibility ?? "public"} choices={choices}
          disabled={disabled} onChange={onEdit ? visibility => update({ visibility }) : null} />
        {renderExtra?.(pf, override)}
      </section>;
    })}
  </div>;
}
