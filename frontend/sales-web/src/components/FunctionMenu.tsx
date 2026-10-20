import React, { useEffect, useRef, useState } from 'react';
import { Check, ChevronRight, Megaphone, MessageSquareReply, Settings2, X } from 'lucide-react';

/** Function values exposed by the composer picker. `qa` is the default. */
export type AssistantFunction = 'qa' | 'content' | 'marketing';

/** The three voices shared by both drafting functions. */
export type ContentTone = 'friendly' | 'formal' | 'concise';

export interface FunctionMenuLabels {
  reply: { label: string; desc: string };
  marketing: { label: string; desc: string };
  toneLabel: string;
  clearLabel: string;
  tones: Array<{ value: ContentTone; label: string }>;
}

interface FunctionMenuProps {
  labels: FunctionMenuLabels;
  /** Currently active function (drives the primary checkmark). */
  value: AssistantFunction;
  tone: ContentTone;
  onSelect: (next: AssistantFunction) => void;
  onSelectTone: (tone: ContentTone) => void;
  /** Reset to the default Q&A function (closes the menu). */
  onClear: () => void;
  onClose: () => void;
  /** Element that opened the menu — excluded from outside-click checks. */
  anchorRef: React.RefObject<HTMLElement | null>;
}

const ROW_BASE =
  'w-full flex items-center gap-2.5 rounded-lg px-2.5 py-2 text-left transition-colors cursor-pointer';

/**
 * Function picker popover: Chức năng (reply / marketing) plus the
 * shared Giọng văn sub-menu. Plain Q&A is the default and has no row —
 * "Đặt lại mặc định" clears whatever is selected.
 */
export const FunctionMenu: React.FC<FunctionMenuProps> = ({
  labels,
  value,
  tone,
  onSelect,
  onSelectTone,
  onClear,
  onClose,
  anchorRef,
}) => {
  const panelRef = useRef<HTMLDivElement | null>(null);
  const [openSubmenu, setOpenSubmenu] = useState<'tone' | null>(null);

  useEffect(() => {
    const onDocDown = (e: MouseEvent) => {
      const target = e.target as Node;
      if (panelRef.current?.contains(target) || anchorRef.current?.contains(target)) {
        return;
      }
      onClose();
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.stopPropagation();
        onClose();
      }
    };
    document.addEventListener('mousedown', onDocDown);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDocDown);
      document.removeEventListener('keydown', onKey);
    };
  }, [anchorRef, onClose]);

  const items: Array<{
    key: AssistantFunction;
    icon: React.ElementType;
    label: string;
    desc: string;
  }> = [
    {
      key: 'content',
      icon: MessageSquareReply,
      label: labels.reply.label,
      desc: labels.reply.desc,
    },
    {
      key: 'marketing',
      icon: Megaphone,
      label: labels.marketing.label,
      desc: labels.marketing.desc,
    },
  ];

  return (
    <div
      ref={panelRef}
      role="menu"
      aria-label={labels.reply.label}
      data-testid="function-menu"
      className="absolute bottom-full right-0 mb-2 w-[19rem] max-w-[calc(100vw-24px)] bg-th-surface-1 border border-th-border-strong rounded-xl shadow-2xl shadow-black/50 p-1.5 z-50 animate-pop-in origin-bottom-right"
    >
      {items.map(({ key, icon: Icon, label, desc }) => {
        const selected = value === key;
        return (
          <button
            key={key}
            type="button"
            role="menuitemradio"
            aria-checked={selected}
            data-testid={`function-${key}`}
            onClick={() => onSelect(key)}
            className={`${ROW_BASE} ${
              selected ? 'bg-th-primary-soft' : 'hover:bg-th-surface-2'
            }`}
          >
            <Icon
              className={`w-4 h-4 shrink-0 ${selected ? 'text-th-primary' : 'text-th-text-muted'}`}
            />
            <span className="flex-1 min-w-0">
              <span
                className={`block text-[13px] font-medium leading-tight ${
                  selected ? 'text-th-primary' : 'text-th-text'
                }`}
              >
                {label}
              </span>
              <span className="block text-[11px] text-th-text-muted leading-tight mt-0.5">
                {desc}
              </span>
            </span>
            {selected ? (
              <Check className="w-4 h-4 text-th-primary shrink-0" data-testid="function-check" />
            ) : (
              <span className="w-4 h-4 shrink-0" aria-hidden="true" />
            )}
          </button>
        );
      })}

      <div className="my-1.5 h-px bg-th-border" role="separator" />

      {/* Giọng văn. Opens rather than toggles: on a pointer device the
          mouseenter has already opened it by the time the click lands. */}
      <div className="relative">
        <button
          type="button"
          role="menuitem"
          aria-haspopup="menu"
          aria-expanded={openSubmenu === 'tone'}
          data-testid="function-submenu-tone"
          onClick={() => setOpenSubmenu('tone')}
          onMouseEnter={() => setOpenSubmenu('tone')}
          className={`${ROW_BASE} ${
            openSubmenu === 'tone' ? 'bg-th-surface-2' : 'hover:bg-th-surface-2'
          }`}
        >
          <Settings2 className="w-4 h-4 shrink-0 text-th-text-muted" />
          <span className="flex-1 text-[13px] text-th-text">{labels.toneLabel}</span>
          <span className="text-[11px] text-th-text-muted truncate max-w-[6.5rem]">
            {labels.tones.find((t) => t.value === tone)?.label}
          </span>
          <ChevronRight className="w-3.5 h-3.5 text-th-text-muted shrink-0" />
        </button>

        {openSubmenu === 'tone' && (
          <SubMenuList
            options={labels.tones}
            selected={tone}
            onSelect={(next) => {
              onSelectTone(next as ContentTone);
              setOpenSubmenu(null);
            }}
          />
        )}
      </div>

      {value !== 'qa' && (
        <>
          <div className="my-1.5 h-px bg-th-border" role="separator" />
          <button
            type="button"
            role="menuitem"
            data-testid="function-clear"
            onClick={onClear}
            className={`${ROW_BASE} hover:bg-th-surface-2 text-th-text-muted hover:text-th-text`}
          >
            <X className="w-4 h-4 shrink-0" />
            <span className="flex-1 text-[13px]">{labels.clearLabel}</span>
          </button>
        </>
      )}
    </div>
  );
};

/**
 * Sub-menu body. On `md+` it is a flyout pinned to the LEFT of its
 * trigger row. Below `md` there is no room, so it renders inline as an
 * indented block inside the same panel.
 */
const SubMenuList: React.FC<{
  options: Array<{ value: string; label: string }>;
  selected: string;
  onSelect: (value: string) => void;
}> = ({ options, selected, onSelect }) => (
  <div
    role="menu"
    className="absolute bottom-full right-full mr-1 w-48 bg-th-surface-1 border border-th-border-strong rounded-xl shadow-2xl shadow-black/50 p-1.5 animate-pop-in max-md:static max-md:mx-2 max-md:my-1 max-md:w-auto max-md:bg-th-bg"
  >
    {options.map((opt) => {
      const isSelected = opt.value === selected;
      return (
        <button
          key={opt.value}
          type="button"
          role="menuitemradio"
          aria-checked={isSelected}
          onClick={() => onSelect(opt.value)}
          className={`w-full flex items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-[13px] transition-colors cursor-pointer ${
            isSelected ? 'bg-th-primary-soft text-th-primary' : 'text-th-text hover:bg-th-surface-2'
          }`}
        >
          {isSelected ? (
            <Check className="w-3.5 h-3.5 shrink-0" />
          ) : (
            <span className="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
          )}
          <span className="truncate">{opt.label}</span>
        </button>
      );
    })}
  </div>
);

export default FunctionMenu;