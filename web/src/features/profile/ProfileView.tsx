import { useCallback, useEffect, useMemo, useState } from "react";
import {
  BookmarkCheck,
  Check,
  Edit3,
  Plus,
  RefreshCw,
  RotateCcw,
  Save,
  ShieldAlert,
  ThumbsDown,
  Trash2,
  UserRound,
  X,
} from "lucide-react";
import { ErrorNotice, LoadingState, PageHeader, TagEditor } from "../../components/Common";
import {
  ApiError,
  createUserMemory,
  deleteUserMemory,
  getFeedbackList,
  getProfile,
  getUserMemories,
  restoreUserMemory,
  revokeFeedback,
  updateProfile,
  updateUserMemory,
} from "../../lib/api";
import { formatDate } from "../../lib/format";
import type {
  ConnectionState,
  FieldProvenance,
  MealFeedback,
  MemoryCategory,
  UserMemory,
  UserProfile,
} from "../../types";

const emptyProfile: UserProfile = {
  displayName: "",
  goals: [],
  tastes: [],
  cuisines: [],
  avoidances: [],
  allergens: [],
  dietaryRestrictions: [],
  location: "",
};

const categoryLabels: Record<MemoryCategory, string> = {
  cooking_habit: "烹饪习惯",
  kitchen_equipment: "厨房设备",
  household: "家庭用餐",
  routine: "日常作息",
  taste_note: "口味备注",
};

const sourceLabels: Record<string, string> = {
  ui_manual: "手动编辑",
  chat_confirmed: "对话确认",
  seed: "初始档案",
  legacy: "历史记录",
};

const feedbackTypeLabels: Record<string, string> = {
  dislike: "不喜欢",
  replace: "已换掉",
  rating: "低分反馈",
  like: "喜欢",
};

function ProvenanceMeta({
  fieldKey,
  metadata,
}: {
  fieldKey: string;
  metadata?: Record<string, FieldProvenance>;
}) {
  const entry = metadata?.[fieldKey];
  if (!entry) return null;
  return (
    <span className="field-provenance" data-provenance-field={fieldKey}>
      <span>{sourceLabels[entry.sourceKind] || entry.sourceKind}</span>
      {entry.updatedAt ? <span> · {formatDate(entry.updatedAt)}</span> : null}
      {entry.sourceKind === "chat_confirmed" && entry.sourceThreadId ? (
        <a href={`?thread=${encodeURIComponent(entry.sourceThreadId)}#chat`}>查看来源</a>
      ) : null}
    </span>
  );
}

export function ProfileView({
  connection,
}: {
  connection: ConnectionState;
}) {
  const [profile, setProfile] = useState<UserProfile | null>(null);
  const [baseline, setBaseline] = useState<UserProfile | null>(null);
  const [memories, setMemories] = useState<UserMemory[]>([]);
  const [feedbacks, setFeedbacks] = useState<MealFeedback[]>([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [reviewOpen, setReviewOpen] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [conflictNotice, setConflictNotice] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);

  const [categoryFilter, setCategoryFilter] = useState<MemoryCategory | "all">("all");
  const [showDeletedMemories, setShowDeletedMemories] = useState(false);
  const [newMemoryCategory, setNewMemoryCategory] = useState<MemoryCategory>("kitchen_equipment");
  const [newMemoryContent, setNewMemoryContent] = useState("");
  const [memoryBusy, setMemoryBusy] = useState(false);
  const [memoryError, setMemoryError] = useState<string | null>(null);
  const [memoryNotice, setMemoryNotice] = useState<string | null>(null);
  const [editingMemoryId, setEditingMemoryId] = useState<string | null>(null);
  const [editingMemoryCategory, setEditingMemoryCategory] =
    useState<MemoryCategory>("kitchen_equipment");
  const [editingMemoryContent, setEditingMemoryContent] = useState("");

  const [feedbackBusyId, setFeedbackBusyId] = useState<string | null>(null);
  const [feedbackError, setFeedbackError] = useState<string | null>(null);

  const loadMemories = useCallback(async (includeDeleted: boolean) => {
    const items = await getUserMemories({ includeDeleted, includeSuperseded: false });
    setMemories(items);
  }, []);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    setConflictNotice(null);
    setMemoryError(null);
    setFeedbackError(null);
    try {
      const [profileData, memoryData, feedbackData] = await Promise.all([
        getProfile(),
        getUserMemories({ includeDeleted: showDeletedMemories }),
        getFeedbackList(),
      ]);
      setProfile(profileData);
      setBaseline(profileData);
      setMemories(memoryData);
      setFeedbacks(feedbackData);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "无法读取用户画像");
      setProfile(null);
      setBaseline(null);
    } finally {
      setLoading(false);
    }
  }, [showDeletedMemories]);

  useEffect(() => {
    if (connection !== "checking") void load();
  }, [connection, load]);

  const isDirty = useMemo(
    () =>
      profile !== null && baseline !== null && JSON.stringify(profile) !== JSON.stringify(baseline),
    [baseline, profile],
  );

  const changedFields = useMemo(() => {
    if (!profile || !baseline) return [];
    const labels: Array<[keyof UserProfile, string]> = [
      ["displayName", "姓名"],
      ["goals", "健康目标"],
      ["tastes", "口味偏好"],
      ["cuisines", "菜系偏好"],
      ["avoidances", "不喜欢"],
      ["allergens", "过敏原"],
      ["dietaryRestrictions", "饮食限制"],
      ["location", "所在城市"],
    ];
    return labels
      .filter(([key]) => JSON.stringify(profile[key]) !== JSON.stringify(baseline[key]))
      .map(([, label]) => label);
  }, [baseline, profile]);

  const activeMemoryCount = useMemo(
    () => memories.filter((item) => item.status === "active").length,
    [memories],
  );

  const filteredMemories = useMemo(
    () =>
      memories.filter(
        (item) =>
          (categoryFilter === "all" || item.category === categoryFilter) &&
          (showDeletedMemories || item.status !== "deleted"),
      ),
    [categoryFilter, memories, showDeletedMemories],
  );

  const submit = async () => {
    if (!profile) return;
    setSaving(true);
    setError(null);
    setConflictNotice(null);
    setSuccess(null);
    try {
      const saved = await updateProfile(profile);
      setProfile(saved);
      setBaseline(saved);
      setReviewOpen(false);
      setSuccess(`饮食偏好已更新（v${saved.profileVersion ?? 1}）。`);
    } catch (caught) {
      if (caught instanceof ApiError && caught.status === 409) {
        setConflictNotice("并发版本冲突：饮食偏好已在其他窗口或对话中更新，请加载最新档案核对后再提交。");
      } else {
        setError(caught instanceof Error ? caught.message : "画像保存失败");
      }
      setReviewOpen(false);
    } finally {
      setSaving(false);
    }
  };

  const update = <K extends keyof UserProfile>(key: K, value: UserProfile[K]) => {
    setProfile((current) => (current ? { ...current, [key]: value } : current));
    setSuccess(null);
    setConflictNotice(null);
  };

  const handleAddMemory = async () => {
    const trimmed = newMemoryContent.trim();
    if (!trimmed || memoryBusy) return;
    setMemoryBusy(true);
    setMemoryError(null);
    setMemoryNotice(null);
    try {
      await createUserMemory({ category: newMemoryCategory, content: trimmed });
      setNewMemoryContent("");
      await loadMemories(showDeletedMemories);
      setMemoryNotice("长期记忆已保存。");
    } catch (caught) {
      setMemoryError(caught instanceof Error ? caught.message : "长期记忆保存失败");
    } finally {
      setMemoryBusy(false);
    }
  };

  const handleSaveMemoryEdit = async (item: UserMemory) => {
    const trimmed = editingMemoryContent.trim();
    if (!trimmed || memoryBusy) return;
    setMemoryBusy(true);
    setMemoryError(null);
    setMemoryNotice(null);
    try {
      await updateUserMemory(item.id, {
        category: editingMemoryCategory,
        content: trimmed,
        expectedVersion: item.version,
      });
      setEditingMemoryId(null);
      await loadMemories(showDeletedMemories);
      setMemoryNotice("长期记忆已更新。");
    } catch (caught) {
      setMemoryError(caught instanceof Error ? caught.message : "长期记忆更新失败");
    } finally {
      setMemoryBusy(false);
    }
  };

  const handleDeleteMemory = async (item: UserMemory) => {
    if (memoryBusy) return;
    setMemoryBusy(true);
    setMemoryError(null);
    setMemoryNotice(null);
    try {
      await deleteUserMemory(item.id, item.version);
      await loadMemories(showDeletedMemories);
      setMemoryNotice("长期记忆已移入已删除列表，可在「设置 → 数据与隐私」中永久清除。");
    } catch (caught) {
      setMemoryError(caught instanceof Error ? caught.message : "删除长期记忆失败");
    } finally {
      setMemoryBusy(false);
    }
  };

  const handleRestoreMemory = async (item: UserMemory) => {
    if (memoryBusy) return;
    setMemoryBusy(true);
    setMemoryError(null);
    setMemoryNotice(null);
    try {
      await restoreUserMemory(item.id);
      await loadMemories(showDeletedMemories);
      setMemoryNotice("长期记忆已恢复为生效状态。");
    } catch (caught) {
      setMemoryError(caught instanceof Error ? caught.message : "恢复长期记忆失败");
    } finally {
      setMemoryBusy(false);
    }
  };

  const handleRevokeFeedback = async (item: MealFeedback) => {
    if (feedbackBusyId) return;
    setFeedbackBusyId(item.id);
    setFeedbackError(null);
    try {
      const updated = await revokeFeedback(item.id, "用户在饮食偏好页手动恢复");
      setFeedbacks((current) =>
        current.map((entry) => (entry.id === updated.id ? updated : entry)),
      );
    } catch (caught) {
      setFeedbackError(caught instanceof Error ? caught.message : "撤销反馈失败");
    } finally {
      setFeedbackBusyId(null);
    }
  };

  return (
    <div className="page-container">
      <PageHeader
        eyebrow="Preference memory"
        title="饮食偏好与记忆"
        description="查看字段修改来源与并发版本，维护过敏原、口味忌口、长期烹饪习惯与菜品反馈。"
        action={
          <button
            className="button button-secondary"
            type="button"
            onClick={() => void load()}
            disabled={loading || connection === "checking"}
          >
            <RefreshCw size={16} className={loading ? "spin" : ""} />
            刷新
          </button>
        }
      />

      <>
          {error ? <ErrorNotice message={error} /> : null}
      {conflictNotice ? (
        <div className="notice notice-warning profile-conflict-notice" role="alert">
          <ShieldAlert size={18} />
          <div>
            <strong>版本冲突</strong>
            <p>{conflictNotice}</p>
          </div>
          <button
            className="button button-secondary button-compact notice-action"
            type="button"
            onClick={() => void load()}
            disabled={loading}
          >
            <RefreshCw size={14} />
            加载最新档案
          </button>
        </div>
      ) : null}
      {success ? (
        <div className="notice notice-success" role="status">
          <Check size={18} />
          <div>
            <strong>保存成功</strong>
            <p>{success}</p>
          </div>
        </div>
      ) : null}

      {loading ? (
        <LoadingState label="正在读取用户画像与长期记忆" />
      ) : profile ? (
        <>
          <form
            className="profile-form"
            onSubmit={(event) => {
              event.preventDefault();
              if (isDirty) setReviewOpen(true);
            }}
          >
            <section className="profile-overview-bar" aria-label="偏好档案概览">
              <div className="profile-overview-identity">
                <span className="profile-overview-avatar" aria-hidden="true">
                  <UserRound size={20} />
                </span>
                <div>
                  <strong>{profile.displayName || "未设置称呼"}</strong>
                  <div className="profile-overview-meta">
                    {profile.location ? <span>{profile.location}</span> : null}
                    <span>档案 v{profile.profileVersion ?? 1}</span>
                    <span>安全 v{profile.safetyVersion ?? 1}</span>
                  </div>
                </div>
              </div>
              <div className="profile-overview-pills">
                <span className={`status-badge ${profile.allergens.length ? "status-error" : "status-neutral"}`}>
                  {profile.allergens.length ? `已登记 ${profile.allergens.length} 项过敏原` : "未登记过敏原"}
                </span>
                <span className="status-badge status-neutral">
                  长期记忆 {activeMemoryCount}/50
                </span>
                <a className="profile-overview-link" href="?diet_section=targets#diet">
                  管理营养目标
                </a>
              </div>
            </section>

            <section className="form-section identity-section">
              <div className="section-heading">
                <div className="section-icon">
                  <UserRound size={18} />
                </div>
                <div>
                  <h2>日常偏好</h2>
                  <p>
                    当前档案版本 v{profile.profileVersion ?? 1} · 安全版本 v
                    {profile.safetyVersion ?? 1}
                  </p>
                </div>
              </div>
              <div className="form-grid form-grid-two">
                <div className="field field-block">
                  <label className="field field-block">
                    <span>姓名</span>
                    <input
                      value={profile.displayName}
                      onChange={(event) => update("displayName", event.target.value)}
                      placeholder="你的称呼"
                      maxLength={80}
                    />
                  </label>
                  <ProvenanceMeta fieldKey="display_name" metadata={profile.fieldMetadata} />
                </div>
                <div className="field field-block">
                  <label className="field field-block">
                    <span>所在城市</span>
                    <input
                      value={profile.location}
                      onChange={(event) => update("location", event.target.value)}
                      placeholder="如：上海"
                      maxLength={100}
                    />
                  </label>
                  <ProvenanceMeta fieldKey="location" metadata={profile.fieldMetadata} />
                </div>
                <div className="field field-block">
                  <label className="field field-block">
                    <span>每日热量目标（kcal）</span>
                    <output className="profile-readonly-output">
                      {profile.dailyCalorieTarget ?? "未设置或为区间目标"}
                    </output>
                  </label>
                  <span className="field-provenance">
                    <a href="?diet_section=targets#diet">营养目标与生效时间线</a>
                  </span>
                </div>
                <label className="field field-block">
                  <span>每日蛋白质目标（g）</span>
                  <output className="profile-readonly-output">
                    {profile.dailyProteinTarget ?? "未设置或为区间目标"}
                  </output>
                </label>
                <div className="field field-block">
                  <label className="field field-block">
                    <span>健康目标</span>
                    <TagEditor
                      value={profile.goals}
                      onChange={(value) => update("goals", value)}
                      placeholder="如：控制体重"
                    />
                  </label>
                  <ProvenanceMeta fieldKey="health_goals" metadata={profile.fieldMetadata} />
                </div>
                <div className="field field-block">
                  <label className="field field-block">
                    <span>口味偏好</span>
                    <TagEditor
                      value={profile.tastes}
                      onChange={(value) => update("tastes", value)}
                      placeholder="如：清淡"
                    />
                  </label>
                  <ProvenanceMeta fieldKey="preferences" metadata={profile.fieldMetadata} />
                </div>
                <div className="field field-block">
                  <label className="field field-block">
                    <span>菜系偏好</span>
                    <TagEditor
                      value={profile.cuisines}
                      onChange={(value) => update("cuisines", value)}
                      placeholder="如：中式"
                    />
                  </label>
                  <ProvenanceMeta fieldKey="cuisines" metadata={profile.fieldMetadata} />
                </div>
                <div className="field field-block">
                  <label className="field field-block">
                    <span>不喜欢的食物</span>
                    <TagEditor
                      value={profile.avoidances}
                      onChange={(value) => update("avoidances", value)}
                      placeholder="如：香菜"
                    />
                  </label>
                  <ProvenanceMeta fieldKey="dislikes" metadata={profile.fieldMetadata} />
                </div>
              </div>
            </section>

            <section className="form-section safety-section">
              <div className="section-heading">
                <div className="section-icon">
                  <ShieldAlert size={18} />
                </div>
                <div>
                  <h2>过敏与饮食限制</h2>
                  <p>请只填写已确认的信息。修改这些字段会同步递增安全版本。</p>
                </div>
              </div>
              <div className="form-grid form-grid-two">
                <div className="field field-block">
                  <label className="field field-block">
                    <span>过敏原</span>
                    <TagEditor
                      value={profile.allergens}
                      onChange={(value) => update("allergens", value)}
                      placeholder="如：花生"
                    />
                  </label>
                  <ProvenanceMeta fieldKey="allergens" metadata={profile.fieldMetadata} />
                </div>
                <div className="field field-block">
                  <label className="field field-block">
                    <span>饮食限制</span>
                    <TagEditor
                      value={profile.dietaryRestrictions}
                      onChange={(value) => update("dietaryRestrictions", value)}
                      placeholder="如：素食"
                    />
                  </label>
                  <ProvenanceMeta fieldKey="dietary_tags" metadata={profile.fieldMetadata} />
                </div>
              </div>
            </section>

            <div className={`form-footer${isDirty ? " is-dirty" : ""}`}>
              <p>
                {isDirty
                  ? `有 ${changedFields.length} 项未保存更改：${changedFields.join("、")}`
                  : profile.updatedAt
                    ? `上次更新于 ${formatDate(profile.updatedAt)} · 版本 v${profile.profileVersion ?? 1}`
                    : "尚无更新记录"}
              </p>
              <div>
                <button
                  className="button button-secondary"
                  type="button"
                  onClick={() => {
                    if (baseline) setProfile(baseline);
                    setConflictNotice(null);
                  }}
                  disabled={!isDirty}
                >
                  <X size={16} />
                  撤销修改
                </button>
                <button
                  className="button button-primary"
                  type="submit"
                  disabled={!isDirty || saving || connection !== "online"}
                >
                  <Save size={16} />
                  保存修改
                </button>
              </div>
            </div>
          </form>

          <section className="form-section memory-section" aria-label="长期记忆条目">
            <div className="section-heading">
              <div className="section-icon">
                <BookmarkCheck size={18} />
              </div>
              <div>
                <h2>长期记忆条目</h2>
                <p>
                  过敏原与每日营养目标请使用上方档案与「饮食记录 - 目标管理」；此处仅保存烹饪习惯、厨房设备、家庭用餐、日常作息与口味备注（已启用{" "}
                  {activeMemoryCount} / 50 条）。
                </p>
              </div>
            </div>

            {memoryError ? <ErrorNotice message={memoryError} /> : null}
            {memoryNotice ? (
              <div className="notice notice-success" role="status">
                <Check size={16} />
                <div>
                  <p>{memoryNotice}</p>
                </div>
              </div>
            ) : null}

            <div className="memory-form">
              <select
                aria-label="长期记忆分类"
                value={newMemoryCategory}
                onChange={(event) => setNewMemoryCategory(event.target.value as MemoryCategory)}
                disabled={memoryBusy || connection !== "online"}
              >
                {Object.entries(categoryLabels).map(([value, label]) => (
                  <option key={value} value={value}>
                    {label}
                  </option>
                ))}
              </select>
              <input
                aria-label="长期记忆内容"
                value={newMemoryContent}
                onChange={(event) => setNewMemoryContent(event.target.value)}
                maxLength={200}
                placeholder="如：家里有空气炸锅，工作日想20分钟内做好晚饭"
                disabled={memoryBusy || connection !== "online"}
              />
              <button
                className="button button-primary button-compact"
                type="button"
                onClick={() => void handleAddMemory()}
                disabled={!newMemoryContent.trim() || memoryBusy || connection !== "online"}
              >
                <Plus size={15} />
                新增记忆
              </button>
            </div>

            <div className="memory-toolbar">
              <label className="memory-filter">
                <span>分类筛选</span>
                <select
                  aria-label="按分类筛选长期记忆"
                  value={categoryFilter}
                  onChange={(event) =>
                    setCategoryFilter(event.target.value as MemoryCategory | "all")
                  }
                >
                  <option value="all">全部分类</option>
                  {Object.entries(categoryLabels).map(([value, label]) => (
                    <option key={value} value={value}>
                      {label}
                    </option>
                  ))}
                </select>
              </label>
              <label className="memory-deleted-toggle">
                <input
                  type="checkbox"
                  checked={showDeletedMemories}
                  onChange={(event) => setShowDeletedMemories(event.target.checked)}
                />
                <span>显示已删除</span>
              </label>
            </div>

            {filteredMemories.length === 0 ? (
              <div className="profile-inline-empty">
                <p className="muted">当前筛选下暂无长期记忆条目。</p>
              </div>
            ) : (
              <ul className="memory-list">
                {filteredMemories.map((item) => (
                  <li
                    key={item.id}
                    className={`memory-card${item.status === "deleted" ? " is-deleted" : ""}`}
                  >
                    <div className="memory-card-meta">
                      <span className="status-badge status-neutral">
                        {categoryLabels[item.category] || item.category}
                      </span>
                      <span
                        className={`status-badge ${item.status === "deleted" ? "status-error" : "status-success"}`}
                      >
                        {item.status === "deleted" ? "已删除" : "生效中"} · v{item.version}
                      </span>
                      <span className="field-provenance">
                        {sourceLabels[item.sourceKind] || item.sourceKind}
                        {item.updatedAt ? ` · ${formatDate(item.updatedAt)}` : ""}
                        {item.sourceKind === "chat_confirmed" && item.sourceThreadId ? (
                          <>
                            {" "}
                            <a href={`?thread=${encodeURIComponent(item.sourceThreadId)}#chat`}>
                              查看来源
                            </a>
                          </>
                        ) : null}
                      </span>
                    </div>

                    {editingMemoryId === item.id ? (
                      <div className="memory-edit-row">
                        <select
                          aria-label="编辑记忆分类"
                          value={editingMemoryCategory}
                          onChange={(event) =>
                            setEditingMemoryCategory(event.target.value as MemoryCategory)
                          }
                          disabled={memoryBusy}
                        >
                          {Object.entries(categoryLabels).map(([value, label]) => (
                            <option key={value} value={value}>
                              {label}
                            </option>
                          ))}
                        </select>
                        <input
                          aria-label="编辑记忆内容"
                          value={editingMemoryContent}
                          onChange={(event) => setEditingMemoryContent(event.target.value)}
                          maxLength={200}
                          disabled={memoryBusy}
                        />
                        <div className="memory-card-actions">
                          <button
                            className="button button-primary button-compact"
                            type="button"
                            onClick={() => void handleSaveMemoryEdit(item)}
                            disabled={!editingMemoryContent.trim() || memoryBusy}
                          >
                            <Check size={14} />
                            保存
                          </button>
                          <button
                            className="button button-secondary button-compact"
                            type="button"
                            onClick={() => setEditingMemoryId(null)}
                            disabled={memoryBusy}
                          >
                            取消
                          </button>
                        </div>
                      </div>
                    ) : (
                      <div className="memory-card-body">
                        <p>{item.content}</p>
                        <div className="memory-card-actions">
                          {item.status === "deleted" ? (
                            <button
                              className="button button-secondary button-compact"
                              type="button"
                              onClick={() => void handleRestoreMemory(item)}
                              disabled={memoryBusy || connection !== "online"}
                            >
                              <RotateCcw size={14} />
                              恢复
                            </button>
                          ) : (
                            <>
                              <button
                                className="button button-secondary button-compact"
                                type="button"
                                onClick={() => {
                                  setEditingMemoryId(item.id);
                                  setEditingMemoryCategory(item.category);
                                  setEditingMemoryContent(item.content);
                                }}
                                disabled={memoryBusy || connection !== "online"}
                              >
                                <Edit3 size={14} />
                                编辑
                              </button>
                              <button
                                className="button button-secondary button-compact"
                                type="button"
                                onClick={() => void handleDeleteMemory(item)}
                                disabled={memoryBusy || connection !== "online"}
                              >
                                <Trash2 size={14} />
                                删除
                              </button>
                            </>
                          )}
                        </div>
                      </div>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section className="form-section feedback-section" aria-label="已反馈菜品">
            <div className="section-heading">
              <div className="section-icon">
                <ThumbsDown size={18} />
              </div>
              <div>
                <h2>已反馈 / 屏蔽菜品</h2>
                <p>标记过不喜欢或换掉的菜品会在推荐中自动避开；需要时可随时恢复推荐。</p>
              </div>
            </div>
            {feedbackError ? <ErrorNotice message={feedbackError} /> : null}
            {feedbacks.length === 0 ? (
              <div className="profile-inline-empty">
                <p className="muted">暂无菜品反馈记录。</p>
              </div>
            ) : (
              <ul className="feedback-list">
                {feedbacks.map((item) => (
                  <li key={item.id} className="feedback-row">
                    <div>
                      <strong>{item.mealName || `菜品 #${item.mealId}`}</strong>
                      <div className="feedback-meta">
                        <span
                          className={`status-badge ${item.revokedAt ? "status-neutral" : "status-running"}`}
                        >
                          {feedbackTypeLabels[item.feedbackType] || item.feedbackType}
                          {item.rating !== undefined ? ` · ${item.rating} 分` : ""}
                        </span>
                        {item.reason ? <span>原因：{item.reason}</span> : null}
                        {item.createdAt ? <span>{formatDate(item.createdAt)}</span> : null}
                        {item.revokedAt ? <span>已恢复推荐</span> : null}
                      </div>
                    </div>
                    {!item.revokedAt && item.feedbackType !== "like" ? (
                      <button
                        className="button button-secondary button-compact"
                        type="button"
                        onClick={() => void handleRevokeFeedback(item)}
                        disabled={feedbackBusyId === item.id || connection !== "online"}
                      >
                        <RotateCcw size={14} />
                        恢复推荐
                      </button>
                    ) : null}
                  </li>
                ))}
              </ul>
            )}
          </section>
        </>
      ) : (
        <div className="empty-data-panel">
          <UserRound size={24} />
          <h2>未读取到用户画像</h2>
          <p>请确认 API 已启动且当前演示用户存在。页面不会自动创建或填充模拟画像。</p>
        </div>
      )}

      {reviewOpen && profile ? (
        <div
          className="modal-backdrop"
          role="presentation"
          onMouseDown={() => !saving && setReviewOpen(false)}
        >
          <section
            className="modal"
            role="dialog"
            aria-modal="true"
            aria-labelledby="profile-review-title"
            onMouseDown={(event) => event.stopPropagation()}
          >
            <div className="modal-heading">
              <div>
                <h2 id="profile-review-title">确认更新饮食偏好</h2>
              </div>
              <button
                className="icon-button"
                type="button"
                onClick={() => setReviewOpen(false)}
                aria-label="关闭"
                disabled={saving}
              >
                <X size={18} />
              </button>
            </div>
            <p className="modal-description">
              这些长期信息会影响后续推荐与安全过滤，请确认内容准确。
            </p>
            <div className="review-summary">
              <span>本次变更字段（基于版本 v{profile.profileVersion ?? 1}）</span>
              <div className="tag-row">
                {changedFields.map((field) => (
                  <span key={field}>{field}</span>
                ))}
              </div>
              {profile.allergens.length ? (
                <p className="safety-copy">
                  <ShieldAlert size={15} />
                  过敏原：{profile.allergens.join("、")}
                </p>
              ) : null}
            </div>
            <div className="modal-actions">
              <button
                className="button button-secondary"
                type="button"
                onClick={() => setReviewOpen(false)}
                disabled={saving}
              >
                返回检查
              </button>
              <button
                className="button button-primary"
                type="button"
                onClick={() => void submit()}
                disabled={saving}
              >
                {saving ? <RefreshCw className="spin" size={16} /> : <Check size={16} />}
                确认保存
              </button>
            </div>
          </section>
        </div>
      ) : null}
      </>
    </div>
  );
}

export { emptyProfile };
