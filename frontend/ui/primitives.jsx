// Shared accessible dialog, menu, tabs, and select primitives built on Radix UI.
import React, { useEffect, useRef, useState } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import * as Menu from "@radix-ui/react-dropdown-menu";
import * as TabsPrimitive from "@radix-ui/react-tabs";

export function Icon({ name, ...props }) {
  return <svg aria-hidden="true" {...props}><use href={`#i-${name}`} /></svg>;
}

export function Sheet({ open, onOpenChange, title, description, children, onReturnFocus, busy = false }) {
  // Retain the real form until Radix finishes its CSS exit, never a cloned form.
  const lastOpen = useRef(null);
  if (open) lastOpen.current = { title, description, children };
  const content = open ? { title, description, children } : lastOpen.current || { title, description, children };
  return <Dialog.Root open={open} onOpenChange={value => { if (!busy) onOpenChange(value); }}>
    <Dialog.Portal>
      <Dialog.Overlay className="wb-sheet-overlay" />
      <Dialog.Content className="wb-sheet" inert={!open || undefined} onCloseAutoFocus={event => {
        event.preventDefault(); onReturnFocus?.();
      }} onInteractOutside={event => event.preventDefault()}
        onEscapeKeyDown={event => {
          // Escape dismisses the innermost existing select/date popup first.
          if (document.querySelector('.wb-sheet .cs-panel,.wb-sheet .dt-panel')) event.preventDefault();
        }}>
        <div className="wb-sheet-heading">
          <div><Dialog.Title className="wb-sheet-title">{content.title}</Dialog.Title>
            <Dialog.Description className="wb-sheet-description">{content.description}</Dialog.Description></div>
          <Dialog.Close className="ghost wb-icon-button" aria-label="关闭面板" disabled={busy}><Icon name="x" /></Dialog.Close>
        </div>
        {content.children}
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>;
}

function actionIcon(button) {
  const action = button.getAttribute("onclick") || "";
  if (button.classList.contains("danger")) return "trash";
  if (/环境/.test(button.textContent)) return /检查|检测/.test(button.textContent) ? "shield" : "settings";
  if (/toggleCookie/.test(action)) return "cookie";
  if (/fingerprint/i.test(action)) return "fingerprint";
  if (/Proxy/.test(action)) return /test/i.test(action) ? "network" : "globe";
  if (/check.*Env/i.test(action)) return "shield";
  if (/Env|Runtime/.test(action)) return "settings";
  if (/扫码/.test(button.textContent)) return "qr";
  if (/login/i.test(action)) return "login";
  if (/refresh/i.test(action)) return "refresh";
  if (/Hub/.test(action)) return "library";
  if (/Browser/.test(action)) return "external";
  return "user";
}

function actionLabel(button) {
  const text = button.textContent.trim();
  return ({ 数据: "查看内容", 环境: "浏览器环境", 指纹: "设备指纹", 代理: "设置代理", 测代理: "测试代理" })[text] || text;
}

export function ActionMenu({ buttons, label = "更多操作", onOpenChange, triggerLabel = "更多", heading = "账号操作", icon = "more" }) {
  const [open, setOpen] = useState(false);
  const trigger = useRef(null), actionPending = useRef(false);
  return <Menu.Root modal={false} onOpenChange={value => { setOpen(value); if (value) actionPending.current = false; onOpenChange?.(value); }}>
    <Menu.Trigger ref={trigger} className={`ghost sm wb-more ${icon === "plus" ? "wb-add-account" : ""}`} aria-label={label}><Icon name={icon} /><span>{triggerLabel}</span>{icon === "plus" && <Icon name="chevron" className="wb-trigger-chevron" />}</Menu.Trigger>
    <Menu.Portal><Menu.Content className="wb-menu" inert={!open || undefined} sideOffset={6} align="end" collisionPadding={12}
      onCloseAutoFocus={event => { if (actionPending.current) event.preventDefault(); }}>
      <Menu.Label className="wb-menu-label">{heading}</Menu.Label>
      {buttons.map((button, index) => <React.Fragment key={index}>
        {button.classList.contains("danger") && <Menu.Separator className="wb-menu-separator" />}
        <Menu.Item className="wb-menu-item" data-danger={button.classList.contains("danger") || undefined}
          disabled={button.disabled} onSelect={() => {
            // Do not wait for the visual exit to run the real operation. Prevent
            // delayed menu auto-focus from stealing focus from its next dialog.
            actionPending.current = true;
            setTimeout(() => {
              trigger.current?.focus({ preventScroll: true });
              button.click();
              if (button.getAttribute("onclick") === "toggleCookie()") document.getElementById("ck-val")?.focus();
            }, 0);
          }}><Icon name={actionIcon(button)} /><span>{actionLabel(button)}</span></Menu.Item>
      </React.Fragment>)}
    </Menu.Content></Menu.Portal>
  </Menu.Root>;
}

export function SelectBox({
  id,
  value,
  onChange,
  options = [],
  placeholder = "请选择",
  ariaLabel,
  ariaDescribedBy,
  className = "",
  full = false,
  disabled = false,
  hidden = false,
  prefixIcon = null,
}) {
  const [open, setOpen] = useState(false);
  if (hidden) return null;
  const strVal = value === undefined || value === null ? "" : String(value);
  const selected = options.find(opt => String(opt.value) === strVal) || null;
  const displayLabel = selected ? selected.label : placeholder;
  const leadIcon = selected?.icon || prefixIcon;
  return (
    <Menu.Root modal={false} open={open} onOpenChange={v => { if (!disabled) setOpen(v); }}>
      <Menu.Trigger
        id={id}
        type="button"
        disabled={disabled}
        aria-label={ariaLabel}
        aria-describedby={ariaDescribedBy}
        className={`mx-select-trg ${full ? "full" : ""} ${!selected ? "is-ph" : ""} ${className}`.trim()}
      >
        <span className="mx-sel-main">
          {selected?.dot && <span className="mx-sel-dot" style={{ background: selected.dot }} aria-hidden="true" />}
          {!selected?.dot && leadIcon && <Icon name={leadIcon} className="mx-sel-ic" />}
          <span className="mx-sel-lbl">{displayLabel}</span>
          {selected?.count !== undefined && selected?.count !== null && (
            <span className="mx-sel-cnt">{selected.count}</span>
          )}
        </span>
        <span className="mx-sel-arr" aria-hidden="true"><Icon name="chevron" /></span>
      </Menu.Trigger>
      <Menu.Portal>
        <Menu.Content
          className="wb-menu mx-select-menu"
          inert={!open || undefined}
          sideOffset={5}
          align="start"
          collisionPadding={10}
          onPointerDown={e => e.stopPropagation()}
          onClick={e => e.stopPropagation()}
        >
          {options.map((opt, idx) => {
            const isSel = String(opt.value) === strVal;
            return (
              <Menu.Item
                key={`${opt.value}-${idx}`}
                className="wb-menu-item mx-select-opt"
                data-selected={isSel || undefined}
                disabled={opt.disabled}
                onSelect={() => {
                  if (!opt.disabled && String(opt.value) !== strVal) {
                    onChange?.(opt.value);
                  }
                }}
              >
                {opt.dot && <span className="mx-sel-dot" style={{ background: opt.dot }} aria-hidden="true" />}
                {!opt.dot && opt.icon && <Icon name={opt.icon} className="mx-sel-opt-ic" />}
                <span className="mx-sel-opt-lbl">{opt.label}</span>
                {opt.count !== undefined && opt.count !== null && (
                  <span className="mx-sel-cnt">{opt.count}</span>
                )}
                <Icon name="check" className="mx-sel-check" />
              </Menu.Item>
            );
          })}
        </Menu.Content>
      </Menu.Portal>
    </Menu.Root>
  );
}

export const Tabs = TabsPrimitive;

function buildPagerRange(current, totalPages) {
  const pages = Math.max(1, Number(totalPages) || 1);
  const page = Math.min(pages, Math.max(1, Number(current) || 1));
  if (pages <= 7) {
    return Array.from({ length: pages }, (_, idx) => idx + 1);
  }
  const result = [1];
  let start = Math.max(2, page - 1);
  let end = Math.min(pages - 1, page + 1);
  if (page <= 3) {
    start = 2;
    end = 5;
  } else if (page >= pages - 2) {
    start = pages - 4;
    end = pages - 1;
  }
  if (start > 2) result.push("...");
  for (let p = start; p <= end; p++) result.push(p);
  if (end < pages - 1) result.push("...");
  result.push(pages);
  return result;
}

export function paginateSlice(list, page, pageSize) {
  const arr = Array.isArray(list) ? list : [];
  const total = arr.length;
  const safeSize = Math.max(1, Number(pageSize) || 20);
  const pages = Math.max(1, Math.ceil(total / safeSize));
  const safePage = Math.min(pages, Math.max(1, Number(page) || 1));
  const start = (safePage - 1) * safeSize;
  return {
    items: arr.slice(start, start + safeSize),
    total,
    page: safePage,
    pageSize: safeSize,
    pages,
  };
}

export function RichPager({
  page = 1,
  pages,
  total = 0,
  pageSize = 20,
  pageSizes = [12, 24, 48, 96],
  unitLabel = "条",
  ariaLabel = "分页导航",
  onPage,
  onPageSize,
  surface = true,
  compact = false,
  className = "",
}) {
  const safeTotal = Math.max(0, Number(total) || 0);
  const safeSize = Math.max(1, Number(pageSize) || 20);
  const safePages = Math.max(1, Number(pages) || Math.ceil(safeTotal / safeSize) || 1);
  const safePage = Math.min(safePages, Math.max(1, Number(page) || 1));
  const [jumpText, setJumpText] = useState(String(safePage));

  useEffect(() => {
    setJumpText(String(safePage));
  }, [safePage]);

  if (safeTotal === 0) return null;

  const startIdx = (safePage - 1) * safeSize + 1;
  const endIdx = Math.min(safeTotal, safePage * safeSize);
  const pageNums = buildPagerRange(safePage, safePages);
  const sizeOptions = [...new Set([...(pageSizes || []), safeSize])].sort((a, b) => a - b);

  const goTo = target => {
    if (typeof onPage !== "function") return;
    const clamped = Math.min(safePages, Math.max(1, Math.round(Number(target) || 1)));
    if (clamped !== safePage) onPage(clamped);
  };

  const commitJump = () => {
    const val = Number(jumpText);
    if (!Number.isFinite(val) || val < 1) {
      setJumpText(String(safePage));
      return;
    }
    const clamped = Math.min(safePages, Math.max(1, Math.round(val)));
    setJumpText(String(clamped));
    goTo(clamped);
  };

  return (
    <div
      className={`rich-pager ${surface ? "rich-pager-surface" : ""} ${compact ? "is-compact" : ""} ${className}`.trim()}
      role="region"
      aria-label={ariaLabel}
    >
      <div className="rich-pager-summary">
        <span className="rich-pager-range">
          <b>{startIdx.toLocaleString()}–{endIdx.toLocaleString()}</b> / 共 <b>{safeTotal.toLocaleString()}</b> {unitLabel}
        </span>
        {safePages <= 1 && (
          <span className="rich-pager-page-tag">第 1 / 1 页</span>
        )}
        {typeof onPageSize === "function" && (
          <div className="rich-pager-size-wrap">
            <SelectBox
              className="rich-pager-size-select"
              value={String(safeSize)}
              onChange={v => {
                const next = Number(v) || safeSize;
                if (next !== safeSize) onPageSize(next);
              }}
              ariaLabel="每页显示条数"
              options={sizeOptions.map(sz => ({ value: String(sz), label: `每页 ${sz} ${unitLabel}` }))}
            />
          </div>
        )}
      </div>

      {safePages > 1 && (
        <nav className="rich-pager-nav" aria-label={ariaLabel}>
          {!compact && (
            <button
              type="button"
              className="ghost sm rich-pager-icon"
              disabled={safePage <= 1}
              onClick={() => goTo(1)}
              title="第一页"
              aria-label="第一页"
            >
              <Icon name="first" />
            </button>
          )}
          <button
            type="button"
            className="ghost sm rich-pager-step"
            disabled={safePage <= 1}
            onClick={() => goTo(safePage - 1)}
            title="上一页"
            aria-label="上一页"
          >
            <Icon name="prev" />
            <span>上一页</span>
          </button>
          <div className="rich-pager-pages">
            {pageNums.map((token, idx) => (
              token === "..." ? (
                <span key={`el-${idx}`} className="rich-pager-ellipsis" aria-hidden="true">…</span>
              ) : (
                <button
                  key={token}
                  type="button"
                  className={`ghost sm rich-pager-num ${token === safePage ? "is-active" : ""}`}
                  aria-current={token === safePage ? "page" : undefined}
                  onClick={() => goTo(token)}
                >
                  {token}
                </button>
              )
            ))}
          </div>
          <button
            type="button"
            className="ghost sm rich-pager-step"
            disabled={safePage >= safePages}
            onClick={() => goTo(safePage + 1)}
            title="下一页"
            aria-label="下一页"
          >
            <span>下一页</span>
            <Icon name="next" />
          </button>
          {!compact && (
            <button
              type="button"
              className="ghost sm rich-pager-icon"
              disabled={safePage >= safePages}
              onClick={() => goTo(safePages)}
              title="最后一页"
              aria-label="最后一页"
            >
              <Icon name="last" />
            </button>
          )}
        </nav>
      )}

      {safePages > 1 && !compact && (
        <div className="rich-pager-tools">
          <label className="rich-pager-jump">
            <span>跳至</span>
            <input
              type="number"
              className="rich-pager-input"
              min={1}
              max={safePages}
              step={1}
              value={jumpText}
              inputMode="numeric"
              aria-label="跳转页码"
              onChange={e => setJumpText(e.target.value)}
              onKeyDown={e => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  commitJump();
                }
              }}
            />
            <span>页</span>
            <button type="button" className="ghost sm rich-pager-go" onClick={commitJump}>确定</button>
          </label>
        </div>
      )}
    </div>
  );
}

const padDt2 = n => String(n).padStart(2, "0");
function parseLocalIso(v) {
  const m = String(v || "").match(/(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/);
  return m ? new Date(+m[1], +m[2] - 1, +m[3], +m[4], +m[5]) : null;
}
function formatLocalIso(d) {
  return `${d.getFullYear()}-${padDt2(d.getMonth() + 1)}-${padDt2(d.getDate())}T${padDt2(d.getHours())}:${padDt2(d.getMinutes())}`;
}
function displayLocalIso(d) {
  return `${d.getFullYear()}-${padDt2(d.getMonth() + 1)}-${padDt2(d.getDate())} ${padDt2(d.getHours())}:${padDt2(d.getMinutes())}`;
}

export function DateTimePicker({
  id,
  value = "",
  onChange,
  placeholder = "留空则立即开始",
  ariaLabel = "选择日期时间",
  disabled = false,
}) {
  const [open, setOpen] = useState(false);
  const parsed = parseLocalIso(value);
  const [view, setView] = useState(() => {
    const base = parsed || new Date();
    return new Date(base.getFullYear(), base.getMonth(), 1);
  });
  const [chosen, setChosen] = useState(parsed);
  const [hour, setHour] = useState(() => (parsed || new Date()).getHours());
  const [minute, setMinute] = useState(() => (parsed || new Date()).getMinutes());

  useEffect(() => {
    if (!open) return;
    const base = parseLocalIso(value) || new Date();
    setView(new Date(base.getFullYear(), base.getMonth(), 1));
    setChosen(parseLocalIso(value));
    setHour(base.getHours());
    setMinute(base.getMinutes());
  }, [open, value]);

  const y = view.getFullYear();
  const m = view.getMonth();
  const lead = (new Date(y, m, 1).getDay() + 6) % 7;
  const days = new Date(y, m + 1, 0).getDate();
  const now = new Date();

  const commit = d => {
    onChange?.(d ? formatLocalIso(d) : "");
    setOpen(false);
  };

  const applyPreset = kind => {
    const d = new Date();
    if (kind === "1h") d.setMinutes(d.getMinutes() + 60, 0, 0);
    else if (kind === "tonight") {
      d.setHours(20, 0, 0, 0);
      if (d <= new Date()) d.setDate(d.getDate() + 1);
    } else if (kind === "tomorrow9") {
      d.setDate(d.getDate() + 1);
      d.setHours(9, 0, 0, 0);
    }
    commit(d);
  };

  return (
    <Menu.Root modal={false} open={open} onOpenChange={v => { if (!disabled) setOpen(v); }}>
      <Menu.Trigger
        id={id}
        type="button"
        disabled={disabled}
        aria-label={ariaLabel}
        className={`dt-trg mx-dt-trg${!parsed ? " ph" : ""}`}
      >
        <span className="dt-lbl">{parsed ? displayLocalIso(parsed) : placeholder}</span>
        <Icon name="calendar" className="dt-ic" />
      </Menu.Trigger>
      <Menu.Portal>
        <Menu.Content
          className="dt-panel mx-dt-panel"
          sideOffset={5}
          align="start"
          collisionPadding={10}
          onPointerDown={e => e.stopPropagation()}
          onClick={e => e.stopPropagation()}
          onKeyDown={e => { if (e.key !== "Escape") e.stopPropagation(); }}
        >
          <div className="dt-head">
            <button type="button" className="dt-nav" aria-label="上个月" onClick={() => setView(new Date(y, m - 1, 1))}><Icon name="prev" /></button>
            <span className="dt-title">{y} 年 {m + 1} 月</span>
            <button type="button" className="dt-nav" aria-label="下个月" onClick={() => setView(new Date(y, m + 1, 1))}><Icon name="next" /></button>
          </div>
          <div className="dt-wk"><span>一</span><span>二</span><span>三</span><span>四</span><span>五</span><span>六</span><span>日</span></div>
          <div className="dt-grid">
            {Array.from({ length: lead }, (_, idx) => <span key={`off-${idx}`} className="dt-day off" />)}
            {Array.from({ length: days }, (_, idx) => {
              const d = idx + 1;
              const isToday = now.getFullYear() === y && now.getMonth() === m && now.getDate() === d;
              const isSel = chosen && chosen.getFullYear() === y && chosen.getMonth() === m && chosen.getDate() === d;
              return (
                <button
                  key={d}
                  type="button"
                  className={`dt-day${isToday ? " today" : ""}${isSel ? " sel" : ""}`}
                  onClick={() => setChosen(new Date(y, m, d, hour, minute))}
                >
                  {d}
                </button>
              );
            })}
          </div>
          <div className="dt-time">
            <span>时间</span>
            <input
              type="number"
              className="dt-h"
              min={0}
              max={23}
              value={padDt2(hour)}
              aria-label="小时"
              onChange={e => setHour(Math.max(0, Math.min(23, parseInt(e.target.value, 10) || 0)))}
            />
            <b>:</b>
            <input
              type="number"
              className="dt-m"
              min={0}
              max={59}
              value={padDt2(minute)}
              aria-label="分钟"
              onChange={e => setMinute(Math.max(0, Math.min(59, parseInt(e.target.value, 10) || 0)))}
            />
          </div>
          <div className="dt-presets">
            <button type="button" className="ghost sm" onClick={() => applyPreset("1h")}>1小时后</button>
            <button type="button" className="ghost sm" onClick={() => applyPreset("tonight")}>今晚20:00</button>
            <button type="button" className="ghost sm" onClick={() => applyPreset("tomorrow9")}>明早09:00</button>
          </div>
          <div className="dt-foot">
            <button type="button" className="ghost sm" onClick={() => commit(null)}>清除</button>
            <button type="button" className="ghost sm" onClick={() => commit(new Date())}>现在</button>
            <button
              type="button"
              className="sm"
              onClick={() => {
                const base = chosen ? new Date(chosen.getTime()) : new Date();
                base.setHours(hour, minute, 0, 0);
                commit(base);
              }}
            >
              确定
            </button>
          </div>
        </Menu.Content>
      </Menu.Portal>
    </Menu.Root>
  );
}
