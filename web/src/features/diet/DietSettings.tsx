import { useEffect, useState } from "react";
import { Check, Save } from "lucide-react";
import { ErrorNotice } from "../../components/Common";
import { dietWrite } from "./api";
import type { DietContext } from "./types";

export function DietSettings({ context, online, onSaved }: { context: DietContext; online: boolean; onSaved: () => void }) {
  const [timezone, setTimezone] = useState(context.timezone);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [savedNotice, setSavedNotice] = useState<string | null>(null);
  useEffect(() => { setTimezone(context.timezone); }, [context.timezone]);
  const zones = [...new Set([context.timezone, Intl.DateTimeFormat().resolvedOptions().timeZone, "America/Denver", "America/Los_Angeles", "America/New_York", "Asia/Shanghai", "Asia/Tokyo", "Europe/London", "UTC"])];
  const save = async () => {
    setBusy(true); setError(null); setSavedNotice(null);
    try {
      await dietWrite("/context", { timezone }, context.diet_epoch, "PATCH");
      setSavedNotice(`已将记餐时区更新为 ${timezone}。`);
      onSaved();
    }
    catch (caught) { setError(caught instanceof Error ? caught.message : "时区保存失败"); }
    finally { setBusy(false); }
  };
  return (
    <div className="diet-timezone">
      {error && <ErrorNotice message={error} />}
      {savedNotice && (
        <div className="notice notice-success" role="status">
          <Check size={16} />
          <div><p>{savedNotice}</p></div>
        </div>
      )}
      <form
        className="diet-timezone-form"
        onSubmit={(event) => { event.preventDefault(); void save(); }}
      >
        <label className="field">
          <span>记餐时区</span>
          <input
            list="diet-timezones"
            value={timezone}
            onChange={(event) => {
              setTimezone(event.target.value);
              setSavedNotice(null);
            }}
            required
            maxLength={120}
          />
        </label>
        <datalist id="diet-timezones">
          {zones.map((zone) => <option key={zone} value={zone} />)}
        </datalist>
        <div className="diet-timezone-actions">
          <button
            className="button button-primary"
            type="submit"
            disabled={busy || !online || timezone === context.timezone}
          >
            <Save size={15} />
            保存时区
          </button>
        </div>
      </form>
    </div>
  );
}
