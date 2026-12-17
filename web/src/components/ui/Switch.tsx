export function Switch({
  id,
  checked,
  onChange,
  label,
  description,
  disabled,
}: {
  id?: string;
  checked: boolean;
  onChange: (checked: boolean) => void;
  label: string;
  description?: string;
  disabled?: boolean;
}) {
  return (
    <div className="ui-switch-row">
      <div className="ui-switch-copy">
        <strong id={id ? `${id}-label` : undefined}>{label}</strong>
        {description ? <small>{description}</small> : null}
      </div>
      <button
        id={id}
        type="button"
        role="switch"
        aria-checked={checked}
        aria-label={label}
        disabled={disabled}
        className="ui-switch"
        onClick={() => onChange(!checked)}
      >
        <span className="ui-switch-thumb" aria-hidden="true" />
      </button>
    </div>
  );
}
