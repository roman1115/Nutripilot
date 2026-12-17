import { useRef, useState } from "react";
import { Eye, LoaderCircle, Target as TargetIcon } from "lucide-react";
import { ErrorNotice } from "../../components/Common";
import { Drawer, FormCard } from "../../components/ui";
import { dietWrite } from "./api";
import { evidence, goalKeys, nutrients } from "./types";
import type { GoalNutrient, Preview, Target } from "./types";

export function TargetsEditor({ date, target, onClose, onPreview }: { date: string; target?: Target; onClose: () => void; onPreview: (value: Preview) => void }) {
  const [effectiveDate, setDate] = useState(target?.effective_date || date);
  const [goals, setGoals] = useState<Record<GoalNutrient, { enabled: boolean; lower: string; upper: string }>>(() => Object.fromEntries(goalKeys.map((key) => [key, { enabled: !!target?.goals[key], lower: target?.goals[key]?.lower || "", upper: target?.goals[key]?.upper || "" }])) as Record<GoalNutrient, { enabled: boolean; lower: string; upper: string }>);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const requestKey = useRef(crypto.randomUUID());

  const enabledCount = goalKeys.filter((key) => goals[key].enabled).length;

  const submit = async () => {
    setBusy(true); setError(null);
    try {
      const values = Object.fromEntries(goalKeys.map((key) => [key, goals[key].enabled ? { lower: goals[key].lower, upper: goals[key].upper || goals[key].lower } : null]));
      onPreview(await dietWrite<Preview>("/previews", { operation: target ? "target_correct" : "target_set", arguments: { action: target ? "correct" : "set", ...(target ? { target_id: target.id, base_version: target.version } : {}), effective_date: effectiveDate, goals: values, evidence: evidence("goal") } }, target?.version, "POST", requestKey.current));
    } catch (caught) { setError(caught instanceof Error ? caught.message : "目标预览失败"); }
    finally { setBusy(false); }
  };

  return (
    <Drawer
      title={target ? "更正历史目标" : "设置营养目标"}
      subtitle="按生效日期建立版本化目标时间线，不会覆盖历史记录当时的对照依据。"
      icon={<TargetIcon size={18} />}
      size="md"
      busy={busy}
      closeLabel="关闭目标设置"
      onClose={onClose}
      onSubmit={(event) => { event.preventDefault(); void submit(); }}
      onFormChange={() => { requestKey.current = crypto.randomUUID(); }}
      footerMeta={<span>生效日 {effectiveDate || "未选"} · 已启用 {enabledCount} 项指标</span>}
      footerActions={
        <>
          <button className="button button-secondary" type="button" disabled={busy} onClick={onClose}>取消</button>
          <button className="button button-primary" type="submit" disabled={busy}>{busy ? <LoaderCircle className="spin" size={16} /> : <Eye size={16} />}查看目标预览</button>
        </>
      }
    >
      {error && <ErrorNotice message={error} />}
      <FormCard step={1} title="生效日期" description="从此日期起自动沿用本组目标，直到下一次变更或停用。">
        <label className="field"><span>生效日期</span><input type="date" value={effectiveDate} required onChange={(event) => setDate(event.target.value)} /></label>
      </FormCard>

      <FormCard step={2} title="每日营养目标指标" description="勾选需要追踪的营养素，上限留空则视为固定目标值。">
        <div className="diet-goal-fields">{goalKeys.map((key) => <fieldset key={key} className={`nutrient-${key}${goals[key].enabled ? " is-enabled" : ""}`}><legend><label><input type="checkbox" checked={goals[key].enabled} onChange={(event) => setGoals((current) => ({ ...current, [key]: { ...current[key], enabled: event.target.checked } }))} /><i aria-hidden="true" />{nutrients[key].name} ({nutrients[key].unit})</label></legend><div className="diet-form-grid">{(["lower", "upper"] as const).map((edge) => <label className="field" key={edge}><span>{edge === "lower" ? "下限或固定值" : "上限"}</span><input inputMode="decimal" type="text" pattern="(0|[1-9][0-9]*)(\.[0-9]{1,6})?" value={goals[key][edge]} required={edge === "lower" && goals[key].enabled} disabled={!goals[key].enabled} onChange={(event) => setGoals((current) => ({ ...current, [key]: { ...current[key], [edge]: event.target.value } }))} /></label>)}</div></fieldset>)}</div>
      </FormCard>
    </Drawer>
  );
}
