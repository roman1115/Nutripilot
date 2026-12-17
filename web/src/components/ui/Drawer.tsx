import { useEffect, useId, useRef } from "react";
import type { FormEventHandler, ReactNode } from "react";
import { X } from "lucide-react";

export interface DrawerProps {
  title: string;
  subtitle?: string;
  icon?: ReactNode;
  size?: "md" | "lg";
  busy?: boolean;
  closeLabel?: string;
  className?: string;
  onClose: () => void;
  onSubmit?: FormEventHandler<HTMLFormElement>;
  onFormChange?: FormEventHandler<HTMLFormElement>;
  footerMeta?: ReactNode;
  footerActions?: ReactNode;
  children: ReactNode;
}

export function Drawer({
  title,
  subtitle,
  icon,
  size = "md",
  busy = false,
  closeLabel = "关闭抽屉",
  className = "",
  onClose,
  onSubmit,
  onFormChange,
  footerMeta,
  footerActions,
  children,
}: DrawerProps) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const titleId = useId();

  useEffect(() => {
    const element = dialogRef.current;
    if (!element) return;
    if (!element.open) {
      element.showModal();
    }
    return () => {
      if (element.open) {
        element.close();
      }
    };
  }, []);

  const bodyAndFooter = (
    <>
      <div className="ui-drawer-body">{children}</div>
      {footerMeta || footerActions ? (
        <footer className="ui-drawer-footer">
          <div className="ui-drawer-footer-meta">{footerMeta}</div>
          <div className="ui-drawer-footer-actions">{footerActions}</div>
        </footer>
      ) : null}
    </>
  );

  return (
    <dialog
      ref={dialogRef}
      className={`ui-drawer ui-drawer-${size}${className ? ` ${className}` : ""}`}
      aria-labelledby={titleId}
      onCancel={(event) => {
        if (busy) {
          event.preventDefault();
        } else {
          onClose();
        }
      }}
      onMouseDown={(event) => {
        if (event.target === dialogRef.current && !busy) {
          onClose();
        }
      }}
    >
      <div className="ui-drawer-surface">
        <header className="ui-drawer-header">
          <div className="ui-drawer-title-group">
            {icon ? (
              <span className="ui-drawer-icon" aria-hidden="true">
                {icon}
              </span>
            ) : null}
            <div className="ui-drawer-heading-copy">
              <h2 id={titleId}>{title}</h2>
              {subtitle ? <p>{subtitle}</p> : null}
            </div>
          </div>
          <button
            type="button"
            className="icon-button"
            title={closeLabel}
            aria-label={closeLabel}
            disabled={busy}
            onClick={onClose}
          >
            <X size={18} />
          </button>
        </header>

        {onSubmit ? (
          <form className="ui-drawer-form" onSubmit={onSubmit} onChange={onFormChange}>
            {bodyAndFooter}
          </form>
        ) : (
          <div className="ui-drawer-form">{bodyAndFooter}</div>
        )}
      </div>
    </dialog>
  );
}

export function FormCard({
  step,
  title,
  description,
  action,
  className = "",
  children,
}: {
  step?: string | number;
  title: string;
  description?: string;
  action?: ReactNode;
  className?: string;
  children: ReactNode;
}) {
  return (
    <section className={`ui-form-card${className ? ` ${className}` : ""}`}>
      <div className="ui-form-card-head">
        <div className="ui-form-card-title">
          {step !== undefined ? (
            <span className="ui-form-step" aria-hidden="true">
              {step}
            </span>
          ) : null}
          <div>
            <h3>{title}</h3>
            {description ? <p>{description}</p> : null}
          </div>
        </div>
        {action ? <div className="ui-form-card-action">{action}</div> : null}
      </div>
      <div className="ui-form-card-body">{children}</div>
    </section>
  );
}
