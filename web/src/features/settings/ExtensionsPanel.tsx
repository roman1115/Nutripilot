import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Bot,
  Check,
  Edit3,
  Globe,
  LoaderCircle,
  Plug,
  Plus,
  RefreshCw,
  RotateCcw,
  Save,
  Search,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Trash2,
  Wrench,
} from "lucide-react";
import { ErrorNotice, LoadingState } from "../../components/Common";
import { Drawer, FormCard, Switch } from "../../components/ui";
import {
  createCustomMCPServer,
  createSubagent,
  deleteCustomMCPServer,
  deleteSubagent,
  getExtensionsCapabilities,
  getExtensionTools,
  listCustomMCPServers,
  listSubagents,
  restoreCustomMCPServer,
  restoreSubagent,
  testCustomMCPServer,
  testDraftCustomMCPServer,
  toggleSubagent,
  updateCustomMCPServer,
  updateSubagent,
} from "../../lib/api";
import { formatDate } from "../../lib/format";
import type {
  ConnectionState,
  CustomMCPServer,
  EffectiveSubagent,
  ExtensionsCapabilities,
  GroupedExtensionTools,
  MCPConnectionTestResult,
} from "../../types";

const mcpStatusLabels: Record<string, string> = {
  ok: "连接正常",
  empty: "无可用工具",
  all_blocked: "全部工具被安全拦截",
  unreachable: "端点不可达",
  auth_failed: "鉴权失败",
  protocol_error: "非标准 MCP 协议",
  ssrf_blocked: "SSRF 安全拦截",
};

const blockedReasonLabels: Record<string, string> = {
  non_readonly_annotation: "非只读注解（readOnlyHint=false / destructiveHint=true）",
  write_like_tool_name: "命名含写/执行动词，已被两层门禁阻断",
};

const mcpTimeoutPresets = [5, 8, 15] as const;

const subagentTemplates = [
  {
    label: "配料对比专员",
    name: "ingredient_scout",
    displayName: "配料对比专员",
    description: "对比市售食品配料表、营养标签与常见替代品的只读顾问，区分库内已验证资料与外部参考线索。",
    systemPrompt:
      "你是只读食品配料与营养标签对比助手。优先核查用户的过敏原、忌口及个人饮食档案，明确区分站内已验证营养资料与网络检索线索，绝不编造缺失营养数值。",
  },
  {
    label: "外食控卡顾问",
    name: "dining_out_advisor",
    displayName: "外食控卡顾问",
    description: "协助分析餐厅点餐搭配、估算隐性油脂与钠含量并给出更均衡替代选择的只读顾问。",
    systemPrompt:
      "你是只读外食搭配与点餐建议助手。结合用户健康目标和过敏原限制给出清淡、均衡的点餐调整建议；对于外食估算数值，必须诚实说明不确定性与估算依据。",
  },
] as const;

interface MCPFormState {
  id: string | null;
  version: number;
  hasExistingSecret: boolean;
  name: string;
  displayName: string;
  endpoint: string;
  useAuth: boolean;
  authHeaderName: string;
  authToken: string;
  clearAuth: boolean;
  timeoutSeconds: number;
  enabled: boolean;
}

const emptyMCPForm: MCPFormState = {
  id: null,
  version: 1,
  hasExistingSecret: false,
  name: "",
  displayName: "",
  endpoint: "",
  useAuth: false,
  authHeaderName: "Authorization",
  authToken: "",
  clearAuth: false,
  timeoutSeconds: 8,
  enabled: true,
};

interface SubagentFormState {
  editingName: string | null;
  version: number;
  name: string;
  displayName: string;
  description: string;
  systemPrompt: string;
  maxSteps: number;
  allowedTools: string[];
  enabled: boolean;
}

const emptySubagentForm: SubagentFormState = {
  editingName: null,
  version: 1,
  name: "",
  displayName: "",
  description: "",
  systemPrompt: "",
  maxSteps: 4,
  allowedTools: ["get_user_profile"],
  enabled: true,
};

export function ExtensionsPanel({ connection }: { connection: ConnectionState }) {
  const [capabilities, setCapabilities] = useState<ExtensionsCapabilities | null>(null);
  const [groupedTools, setGroupedTools] = useState<GroupedExtensionTools | null>(null);
  const [servers, setServers] = useState<CustomMCPServer[]>([]);
  const [subagents, setSubagents] = useState<EffectiveSubagent[]>([]);
  const [includeDeletedMCP, setIncludeDeletedMCP] = useState(false);
  const [includeDeletedSubagents, setIncludeDeletedSubagents] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const [mcpFormOpen, setMcpFormOpen] = useState(false);
  const [mcpForm, setMcpForm] = useState<MCPFormState>(emptyMCPForm);
  const [mcpFormError, setMcpFormError] = useState<string | null>(null);
  const [mcpBusy, setMcpBusy] = useState(false);
  const [draftTestResult, setDraftTestResult] = useState<MCPConnectionTestResult | null>(null);
  const [toolSelections, setToolSelections] = useState<Record<string, string[]>>({});
  const [serverBusyId, setServerBusyId] = useState<string | null>(null);

  const [subFormOpen, setSubFormOpen] = useState(false);
  const [subForm, setSubForm] = useState<SubagentFormState>(emptySubagentForm);
  const [subFormError, setSubFormError] = useState<string | null>(null);
  const [subToolQuery, setSubToolQuery] = useState("");
  const [subBusy, setSubBusy] = useState(false);
  const [subItemBusyName, setSubItemBusyName] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [caps, tools, mcpList, subList] = await Promise.all([
        getExtensionsCapabilities(),
        getExtensionTools(),
        listCustomMCPServers({ includeDeleted: includeDeletedMCP }),
        listSubagents({ includeDeleted: includeDeletedSubagents }),
      ]);
      setCapabilities(caps);
      setGroupedTools(tools);
      setServers(mcpList);
      setSubagents(subList);
      setToolSelections(
        Object.fromEntries(mcpList.map((srv) => [srv.id, [...srv.enabledToolNames]])),
      );
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "无法读取扩展与子代理配置");
    } finally {
      setLoading(false);
    }
  }, [includeDeletedMCP, includeDeletedSubagents]);

  useEffect(() => {
    if (connection !== "checking") {
      void load();
    }
  }, [connection, load]);

  const builtinSubagents = useMemo(
    () => subagents.filter((item) => item.builtin),
    [subagents],
  );
  const customSubagents = useMemo(
    () => subagents.filter((item) => !item.builtin),
    [subagents],
  );

  const builtinToolsGrouped = useMemo(() => {
    const query = subToolQuery.trim().toLowerCase();
    const groups = new Map<string, Array<{ name: string; label: string }>>();
    for (const item of groupedTools?.selectableSubagentTools.builtin ?? []) {
      if (
        query &&
        !item.label.toLowerCase().includes(query) &&
        !item.name.toLowerCase().includes(query) &&
        !item.group.toLowerCase().includes(query)
      ) {
        continue;
      }
      const bucket = groups.get(item.group) ?? [];
      bucket.push({ name: item.name, label: item.label });
      groups.set(item.group, bucket);
    }
    return Array.from(groups.entries());
  }, [groupedTools, subToolQuery]);

  const filteredExternalMcpTools = useMemo(() => {
    const query = subToolQuery.trim().toLowerCase();
    const all = groupedTools?.selectableSubagentTools.externalMcp ?? [];
    if (!query) return all;
    return all.filter(
      (tool) =>
        tool.name.toLowerCase().includes(query) ||
        tool.serverDisplayName.toLowerCase().includes(query) ||
        tool.fullName.toLowerCase().includes(query),
    );
  }, [groupedTools, subToolQuery]);

  const openCreateMCP = () => {
    setMcpForm(emptyMCPForm);
    setMcpFormError(null);
    setDraftTestResult(null);
    setMcpFormOpen(true);
  };

  const openEditMCP = (srv: CustomMCPServer) => {
    setMcpForm({
      id: srv.id,
      version: srv.version,
      hasExistingSecret: srv.hasAuthSecret,
      name: srv.name,
      displayName: srv.displayName,
      endpoint: srv.endpoint,
      useAuth: Boolean(srv.authHeaderName || srv.hasAuthSecret),
      authHeaderName: srv.authHeaderName || "Authorization",
      authToken: "",
      clearAuth: false,
      timeoutSeconds: srv.timeoutSeconds,
      enabled: srv.enabled,
    });
    setMcpFormError(null);
    setDraftTestResult(null);
    setMcpFormOpen(true);
  };

  const handleTestDraftMCP = async () => {
    if (!mcpForm.endpoint.trim()) {
      setMcpFormError("请先填写远程 Streamable HTTP MCP 地址。");
      return;
    }
    setMcpBusy(true);
    setMcpFormError(null);
    try {
      const result = await testDraftCustomMCPServer({
        endpoint: mcpForm.endpoint,
        authHeaderName: mcpForm.useAuth && !mcpForm.clearAuth ? mcpForm.authHeaderName : undefined,
        authToken: mcpForm.useAuth && !mcpForm.clearAuth ? mcpForm.authToken : undefined,
        timeoutSeconds: mcpForm.timeoutSeconds,
        serverId: mcpForm.id ?? undefined,
      });
      setDraftTestResult(result);
    } catch (caught) {
      setMcpFormError(caught instanceof Error ? caught.message : "连接测试失败");
    } finally {
      setMcpBusy(false);
    }
  };

  const handleSaveMCP = async (event: React.FormEvent) => {
    event.preventDefault();
    setMcpBusy(true);
    setMcpFormError(null);
    setError(null);
    setNotice(null);
    try {
      if (mcpForm.id) {
        await updateCustomMCPServer(mcpForm.id, {
          expectedVersion: mcpForm.version,
          displayName: mcpForm.displayName,
          endpoint: mcpForm.endpoint,
          timeoutSeconds: mcpForm.timeoutSeconds,
          enabled: mcpForm.enabled,
          clearAuth: mcpForm.clearAuth || !mcpForm.useAuth,
          ...(mcpForm.useAuth && !mcpForm.clearAuth
            ? {
                authHeaderName: mcpForm.authHeaderName,
                ...(mcpForm.authToken.trim() ? { authToken: mcpForm.authToken } : {}),
              }
            : {}),
        });
        setNotice(`已更新自定义 MCP「${mcpForm.displayName}」。`);
      } else {
        await createCustomMCPServer({
          name: mcpForm.name,
          displayName: mcpForm.displayName,
          endpoint: mcpForm.endpoint,
          timeoutSeconds: mcpForm.timeoutSeconds,
          enabled: mcpForm.enabled,
          ...(mcpForm.useAuth
            ? { authHeaderName: mcpForm.authHeaderName, authToken: mcpForm.authToken }
            : {}),
        });
        setNotice(`已添加自定义只读 MCP「${mcpForm.displayName}」，请点击「测试发现」拉取可用工具。`);
      }
      setMcpFormOpen(false);
      await load();
    } catch (caught) {
      setMcpFormError(caught instanceof Error ? caught.message : "保存自定义 MCP 失败");
    } finally {
      setMcpBusy(false);
    }
  };

  const handleTestServer = async (srv: CustomMCPServer) => {
    setServerBusyId(srv.id);
    setError(null);
    setNotice(null);
    try {
      const res = await testCustomMCPServer(srv.id);
      setNotice(
        `MCP「${srv.displayName}」检测结果：${mcpStatusLabels[res.test.status] || res.test.status}（可用只读 ${res.test.allowedCount} 项，拦截 ${res.test.blockedCount} 项）`,
      );
      await load();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "测试 MCP 连接失败");
    } finally {
      setServerBusyId(null);
    }
  };

  const handleSaveServerTools = async (srv: CustomMCPServer) => {
    setServerBusyId(srv.id);
    setError(null);
    setNotice(null);
    try {
      const selected = toolSelections[srv.id] ?? srv.enabledToolNames;
      await updateCustomMCPServer(srv.id, {
        expectedVersion: srv.version,
        enabledToolNames: selected,
      });
      setNotice(`已保存「${srv.displayName}」的只读工具白名单（${selected.length} 项）。`);
      await load();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "保存工具选择失败");
    } finally {
      setServerBusyId(null);
    }
  };

  const handleDeleteServer = async (srv: CustomMCPServer) => {
    setServerBusyId(srv.id);
    setError(null);
    setNotice(null);
    try {
      await deleteCustomMCPServer(srv.id, srv.version);
      setNotice(`已软删除「${srv.displayName}」，7 天内可恢复。`);
      await load();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "删除 MCP 失败");
    } finally {
      setServerBusyId(null);
    }
  };

  const handleRestoreServer = async (srv: CustomMCPServer) => {
    setServerBusyId(srv.id);
    setError(null);
    setNotice(null);
    try {
      await restoreCustomMCPServer(srv.id);
      setNotice(`已恢复 MCP「${srv.displayName}」。`);
      await load();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "恢复 MCP 失败");
    } finally {
      setServerBusyId(null);
    }
  };

  const openCreateSubagent = () => {
    setSubForm(emptySubagentForm);
    setSubFormError(null);
    setSubToolQuery("");
    setSubFormOpen(true);
  };

  const openEditSubagent = (agent: EffectiveSubagent) => {
    setSubForm({
      editingName: agent.name,
      version: agent.version,
      name: agent.name,
      displayName: agent.displayName,
      description: agent.description,
      systemPrompt: agent.systemPrompt,
      maxSteps: agent.maxSteps,
      allowedTools: [...agent.allowedTools],
      enabled: agent.enabled,
    });
    setSubFormError(null);
    setSubToolQuery("");
    setSubFormOpen(true);
  };

  const handleSaveSubagent = async (event: React.FormEvent) => {
    event.preventDefault();
    setSubBusy(true);
    setSubFormError(null);
    setError(null);
    setNotice(null);
    try {
      if (subForm.editingName) {
        await updateSubagent(subForm.editingName, {
          expectedVersion: subForm.version,
          displayName: subForm.displayName,
          description: subForm.description,
          systemPrompt: subForm.systemPrompt,
          maxSteps: subForm.maxSteps,
          allowedTools: subForm.allowedTools,
          enabled: subForm.enabled,
        });
        setNotice(`已更新专家子代理「${subForm.displayName}」。`);
      } else {
        await createSubagent({
          name: subForm.name,
          displayName: subForm.displayName,
          description: subForm.description,
          systemPrompt: subForm.systemPrompt,
          maxSteps: subForm.maxSteps,
          allowedTools: subForm.allowedTools,
          enabled: subForm.enabled,
        });
        setNotice(`已创建只读专家子代理「${subForm.displayName}」。`);
      }
      setSubFormOpen(false);
      await load();
    } catch (caught) {
      setSubFormError(caught instanceof Error ? caught.message : "保存子代理失败");
    } finally {
      setSubBusy(false);
    }
  };

  const handleToggleSubagent = async (agent: EffectiveSubagent) => {
    setSubItemBusyName(agent.name);
    setError(null);
    setNotice(null);
    try {
      await toggleSubagent(agent.name, !agent.enabled);
      setNotice(`已${!agent.enabled ? "启用" : "停用"}子代理「${agent.displayName}」。`);
      await load();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "切换子代理状态失败");
    } finally {
      setSubItemBusyName(null);
    }
  };

  const handleDeleteSubagent = async (agent: EffectiveSubagent) => {
    setSubItemBusyName(agent.name);
    setError(null);
    setNotice(null);
    try {
      await deleteSubagent(agent.name, agent.version);
      setNotice(`已软删除自定义子代理「${agent.displayName}」，7 天内可恢复。`);
      await load();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "删除子代理失败");
    } finally {
      setSubItemBusyName(null);
    }
  };

  const handleRestoreSubagent = async (agent: EffectiveSubagent) => {
    setSubItemBusyName(agent.name);
    setError(null);
    setNotice(null);
    try {
      await restoreSubagent(agent.name);
      setNotice(`已恢复自定义子代理「${agent.displayName}」。`);
      await load();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "恢复子代理失败");
    } finally {
      setSubItemBusyName(null);
    }
  };

  if (loading && !capabilities) {
    return <LoadingState label="正在读取 MCP 与子代理配置" />;
  }

  return (
    <div className="extensions-panel">
      {error ? <ErrorNotice message={error} /> : null}
      {notice ? (
        <div className="notice notice-success" role="status">
          <Check size={17} />
          <div><p>{notice}</p></div>
        </div>
      ) : null}

      <section className="form-section">
        <div className="section-heading">
          <div className="section-icon"><Globe size={18} /></div>
          <div>
            <h2>联网研究后端状态</h2>
            <p>
              联网 API 密钥仅托管于服务端环境变量；在聊天输入框旁点击「联网搜索 / 深度研究」按轮次授权启用。
            </p>
          </div>
          <button
            className="button button-secondary button-compact"
            type="button"
            onClick={() => void load()}
            disabled={loading}
          >
            <RefreshCw size={14} className={loading ? "spin" : ""} />
            刷新
          </button>
        </div>
        <div className="extensions-status-strip">
          <span className={`status-badge ${capabilities?.webResearchEnabled ? "status-success" : "status-neutral"}`}>
            {capabilities?.webResearchEnabled ? "联网研究已就绪" : "联网研究未开启"}
          </span>
          <span className="muted">
            当前适配器：{capabilities?.webResearchProvider || "off"} · 网络结果仅标为「网络参考（未核验）」，不会覆盖站内营养或过敏原证据
          </span>
        </div>
      </section>

      <section className="form-section">
        <div className="section-heading">
          <div className="section-icon"><Plug size={18} /></div>
          <div>
            <h2>
              自定义只读 MCP Server（{capabilities?.mcpServerCount ?? 0}/{capabilities?.maxMcpServers ?? 10}）
            </h2>
            <p>
              仅支持远程 Streamable HTTP 协议与只读工具；鉴权凭据按 AES-256-GCM 加密存储且永不回传前端。
            </p>
          </div>
          <div className="memory-card-actions">
            <label className="memory-deleted-toggle">
              <input
                type="checkbox"
                checked={includeDeletedMCP}
                onChange={(event) => setIncludeDeletedMCP(event.target.checked)}
              />
              显示已删除（7天恢复）
            </label>
            <button
              className="button button-primary button-compact"
              type="button"
              disabled={connection !== "online"}
              onClick={openCreateMCP}
            >
              <Plus size={14} />
              新增只读 MCP
            </button>
          </div>
        </div>

        {!servers.length ? (
          <div className="extension-empty-card">
            <Plug size={22} aria-hidden="true" />
            <div>
              <strong>暂未配置自定义只读 MCP Server</strong>
              <p>可接入外部食品数据库、当季食材或营养百科的 Streamable HTTP 只读工具。</p>
            </div>
            <button
              className="button button-secondary button-compact"
              type="button"
              disabled={connection !== "online"}
              onClick={openCreateMCP}
            >
              <Plus size={14} />
              立即接入
            </button>
          </div>
        ) : (
          <ul className="memory-list">
            {servers.map((srv) => {
              const isDeleted = Boolean(srv.deletedAt);
              const busy = serverBusyId === srv.id;
              const allowedTools = srv.discoveredTools.filter((tool) => tool.readOnlyAllowed);
              const blockedTools = srv.discoveredTools.filter((tool) => !tool.readOnlyAllowed);
              const currentChecked = toolSelections[srv.id] ?? srv.enabledToolNames;
              return (
                <li className={`memory-card${isDeleted ? " is-deleted" : ""}`} key={srv.id}>
                  <div className="memory-card-meta">
                    <div className="memory-card-actions">
                      <strong>{srv.displayName}</strong>
                      <span className="status-badge status-neutral">{srv.name}</span>
                      <span className={`status-badge ${srv.enabled && !isDeleted ? "status-success" : "status-neutral"}`}>
                        {isDeleted ? "已软删除" : srv.enabled ? "已启用" : "已停用"}
                      </span>
                      {srv.lastTestStatus ? (
                        <span
                          className={`status-badge ${
                            srv.lastTestStatus === "ok"
                              ? "status-success"
                              : srv.lastTestStatus === "empty"
                                ? "status-neutral"
                                : "status-running"
                          }`}
                        >
                          {mcpStatusLabels[srv.lastTestStatus] || srv.lastTestStatus}
                        </span>
                      ) : null}
                    </div>
                    <div className="memory-card-actions">
                      {!isDeleted ? (
                        <>
                          <button
                            className="button button-secondary button-compact"
                            type="button"
                            disabled={busy}
                            onClick={() => void handleTestServer(srv)}
                          >
                            <RefreshCw size={13} className={busy ? "spin" : ""} />
                            测试发现
                          </button>
                          <button
                            className="button button-secondary button-compact"
                            type="button"
                            disabled={busy}
                            onClick={() => openEditMCP(srv)}
                          >
                            <Edit3 size={13} />
                            编辑
                          </button>
                          <button
                            className="button button-secondary button-compact"
                            type="button"
                            disabled={busy}
                            onClick={() => void handleDeleteServer(srv)}
                          >
                            <Trash2 size={13} />
                            删除
                          </button>
                        </>
                      ) : (
                        <button
                          className="button button-primary button-compact"
                          type="button"
                          disabled={busy}
                          onClick={() => void handleRestoreServer(srv)}
                        >
                          <RotateCcw size={13} />
                          恢复
                        </button>
                      )}
                    </div>
                  </div>
                  <p className="extension-endpoint">{srv.endpoint}</p>
                  <div className="feedback-meta">
                    <span>v{srv.version}</span>
                    <span>超时 {srv.timeoutSeconds}s</span>
                    <span>
                      鉴权：{srv.hasAuthSecret ? `${srv.authHeaderName}: ${srv.authTokenMasked || "****"}` : "无"}
                    </span>
                    {srv.lastTestedAt ? <span>最近测试：{formatDate(srv.lastTestedAt)}</span> : null}
                  </div>
                  {srv.lastTestError ? <p className="extension-error-copy">{srv.lastTestError}</p> : null}

                  {!isDeleted && srv.discoveredTools.length > 0 ? (
                    <div className="extension-discovered-box">
                      <div className="extension-discovered-head">
                        <strong>可用只读工具（勾选后可在会话中启用）</strong>
                        {allowedTools.length ? (
                          <button
                            className="button button-secondary button-compact"
                            type="button"
                            disabled={busy}
                            onClick={() => void handleSaveServerTools(srv)}
                          >
                            <Check size={13} />
                            保存工具勾选
                          </button>
                        ) : null}
                      </div>
                      {allowedTools.length ? (
                        <div className="extension-tool-grid">
                          {allowedTools.map((tool) => {
                            const checked = currentChecked.includes(tool.name);
                            return (
                              <label
                                className={`extension-tool-option${checked ? " is-selected" : ""}`}
                                key={tool.name}
                              >
                                <input
                                  type="checkbox"
                                  checked={checked}
                                  onChange={(event) => {
                                    const next = event.target.checked
                                      ? Array.from(new Set([...currentChecked, tool.name]))
                                      : currentChecked.filter((item) => item !== tool.name);
                                    setToolSelections((prev) => ({ ...prev, [srv.id]: next }));
                                  }}
                                />
                                <div>
                                  <strong>{tool.name}</strong>
                                  {tool.description ? <small>{tool.description}</small> : null}
                                </div>
                              </label>
                            );
                          })}
                        </div>
                      ) : (
                        <p className="muted">该 MCP 未发现可安全放行的只读工具。</p>
                      )}
                      {blockedTools.length ? (
                        <div className="extension-blocked-list">
                          <span>已自动拦截的非只读工具（{blockedTools.length}）：</span>
                          {blockedTools.map((tool) => (
                            <span className="extension-blocked-pill" key={tool.name}>
                              <ShieldAlert size={12} />
                              {tool.name} ·{" "}
                              {blockedReasonLabels[tool.blockedReason || ""] || tool.blockedReason}
                            </span>
                          ))}
                        </div>
                      ) : null}
                    </div>
                  ) : null}
                </li>
              );
            })}
          </ul>
        )}
      </section>

      <section className="form-section">
        <div className="section-heading">
          <div className="section-icon"><Bot size={18} /></div>
          <div>
            <h2>
              专家子代理（内置 {builtinSubagents.length} · 自定义 {customSubagents.filter((s) => !s.deletedAt).length}/{capabilities?.maxCustomSubagents ?? 20}）
            </h2>
            <p>
              主规划模型按本轮授权将专项检索/整理任务委托给只读子代理，中间噪声不灌入主对话记忆；严禁嵌套与写库。
            </p>
          </div>
          <div className="memory-card-actions">
            <label className="memory-deleted-toggle">
              <input
                type="checkbox"
                checked={includeDeletedSubagents}
                onChange={(event) => setIncludeDeletedSubagents(event.target.checked)}
              />
              显示已删除（7天恢复）
            </label>
            <button
              className="button button-primary button-compact"
              type="button"
              disabled={connection !== "online"}
              onClick={openCreateSubagent}
            >
              <Plus size={14} />
              新建自定义子代理
            </button>
          </div>
        </div>

        <ul className="memory-list">
          {builtinSubagents.map((agent) => (
            <li className="memory-card" key={agent.name}>
              <div className="memory-card-meta">
                <div className="memory-card-actions">
                  <strong>{agent.displayName}</strong>
                  <span className="status-badge status-running">内置只读</span>
                  <span className={`status-badge ${agent.enabled ? "status-success" : "status-neutral"}`}>
                    {agent.enabled ? "已启用" : "已停用"}
                  </span>
                </div>
                <button
                  className="button button-secondary button-compact"
                  type="button"
                  disabled={subItemBusyName === agent.name}
                  onClick={() => void handleToggleSubagent(agent)}
                >
                  {agent.enabled ? "停用" : "启用"}
                </button>
              </div>
              <p className="extension-sub-desc">{agent.description}</p>
              <div className="tag-row">
                {agent.allowedTools.map((toolName) => (
                  <span key={toolName}>{toolName}</span>
                ))}
              </div>
            </li>
          ))}
        </ul>

        {customSubagents.length ? (
          <ul className="memory-list extension-custom-subagent-list">
            {customSubagents.map((agent) => {
              const isDeleted = Boolean(agent.deletedAt);
              const busy = subItemBusyName === agent.name;
              return (
                <li className={`memory-card${isDeleted ? " is-deleted" : ""}`} key={agent.name}>
                  <div className="memory-card-meta">
                    <div className="memory-card-actions">
                      <strong>{agent.displayName}</strong>
                      <span className="status-badge status-neutral">{agent.name}</span>
                      <span className={`status-badge ${agent.enabled && !isDeleted ? "status-success" : "status-neutral"}`}>
                        {isDeleted ? "已软删除" : agent.enabled ? "已启用" : "已停用"}
                      </span>
                      {agent.staleTools.length > 0 ? (
                        <span className="status-badge status-running">
                          <ShieldCheck size={12} /> 含 {agent.staleTools.length} 个失效 MCP 工具
                        </span>
                      ) : null}
                    </div>
                    <div className="memory-card-actions">
                      {!isDeleted ? (
                        <>
                          <button
                            className="button button-secondary button-compact"
                            type="button"
                            disabled={busy}
                            onClick={() => void handleToggleSubagent(agent)}
                          >
                            {agent.enabled ? "停用" : "启用"}
                          </button>
                          <button
                            className="button button-secondary button-compact"
                            type="button"
                            disabled={busy}
                            onClick={() => openEditSubagent(agent)}
                          >
                            <Edit3 size={13} />
                            编辑
                          </button>
                          <button
                            className="button button-secondary button-compact"
                            type="button"
                            disabled={busy}
                            onClick={() => void handleDeleteSubagent(agent)}
                          >
                            <Trash2 size={13} />
                            删除
                          </button>
                        </>
                      ) : (
                        <button
                          className="button button-primary button-compact"
                          type="button"
                          disabled={busy}
                          onClick={() => void handleRestoreSubagent(agent)}
                        >
                          <RotateCcw size={13} />
                          恢复
                        </button>
                      )}
                    </div>
                  </div>
                  <p className="extension-sub-desc">{agent.description}</p>
                  {agent.staleTools.length > 0 ? (
                    <p className="extension-error-copy">
                      下列已绑定的外部 MCP 工具目前未启用或已删除，请编辑移除或恢复对应 MCP：{agent.staleTools.join("、")}
                    </p>
                  ) : null}
                  <div className="tag-row">
                    <span>最多 {agent.maxSteps} 步 · v{agent.version}</span>
                    {agent.allowedTools.map((toolName) => (
                      <span key={toolName}>{toolName}</span>
                    ))}
                  </div>
                </li>
              );
            })}
          </ul>
        ) : (
          <div className="extension-empty-card">
            <Bot size={22} aria-hidden="true" />
            <div>
              <strong>尚未创建自定义专家子代理</strong>
              <p>可针对配料对比、外食点餐等高频场景定义专属只读助手。</p>
            </div>
            <button
              className="button button-secondary button-compact"
              type="button"
              disabled={connection !== "online"}
              onClick={openCreateSubagent}
            >
              <Plus size={14} />
              创建一个
            </button>
          </div>
        )}
      </section>

      {mcpFormOpen ? (
        <Drawer
          title={mcpForm.id ? "编辑自定义只读 MCP" : "新增自定义只读 MCP"}
          subtitle="仅支持远程 Streamable HTTP 协议；系统将自动执行 SSRF 防护与只读工具白名单校验。"
          icon={<Plug size={18} />}
          size="md"
          busy={mcpBusy}
          closeLabel="关闭 MCP 表单"
          className="extension-drawer"
          onClose={() => setMcpFormOpen(false)}
          onSubmit={(event) => void handleSaveMCP(event)}
          footerMeta={
            <span>
              只读门禁 · 超时 {mcpForm.timeoutSeconds}s ·{" "}
              {mcpForm.useAuth && !mcpForm.clearAuth ? "携带鉴权 Header" : "无鉴权 Header"}
            </span>
          }
          footerActions={
            <>
              <button
                className="button button-ghost"
                type="button"
                disabled={mcpBusy}
                onClick={() => setMcpFormOpen(false)}
              >
                取消
              </button>
              <button
                className="button button-secondary"
                type="button"
                disabled={mcpBusy}
                onClick={() => void handleTestDraftMCP()}
              >
                {mcpBusy ? <LoaderCircle size={15} className="spin" /> : <Wrench size={15} />}
                测试连接并发现工具
              </button>
              <button className="button button-primary" type="submit" disabled={mcpBusy}>
                {mcpBusy ? <LoaderCircle size={15} className="spin" /> : <Save size={15} />}
                保存 MCP
              </button>
            </>
          }
        >
          {mcpFormError ? <ErrorNotice message={mcpFormError} /> : null}

          <FormCard
            step={1}
            title="基础信息与服务地址"
            description="配置 MCP 服务唯一标识、展示名称及远程 Streamable HTTP 接入端点。"
          >
            <div className="ui-form-grid">
              <label className="field">
                <span>服务标识（英文/数字/_/-）</span>
                <input
                  type="text"
                  required
                  disabled={Boolean(mcpForm.id)}
                  pattern="[A-Za-z0-9_-]{2,64}"
                  placeholder="例如 amap"
                  value={mcpForm.name}
                  onChange={(event) => setMcpForm((prev) => ({ ...prev, name: event.target.value }))}
                />
              </label>
              <label className="field">
                <span>显示名称</span>
                <input
                  type="text"
                  required
                  maxLength={80}
                  placeholder="例如 高德生活天气"
                  value={mcpForm.displayName}
                  onChange={(event) => setMcpForm((prev) => ({ ...prev, displayName: event.target.value }))}
                />
              </label>
              <label className="field ui-form-span-2">
                <span>Streamable HTTP Endpoint</span>
                <input
                  type="url"
                  required
                  maxLength={512}
                  placeholder="https://mcp.example.com/mcp"
                  value={mcpForm.endpoint}
                  onChange={(event) => setMcpForm((prev) => ({ ...prev, endpoint: event.target.value }))}
                />
              </label>
            </div>
            <Switch
              id="mcp-enabled-switch"
              checked={mcpForm.enabled}
              onChange={(checked) => setMcpForm((prev) => ({ ...prev, enabled: checked }))}
              label="启用该服务器"
              description="停用后，已勾选工具在对话与子代理中将暂时不可选。"
            />
          </FormCard>

          <FormCard
            step={2}
            title="鉴权与超时设置"
            description="鉴权密钥在服务端按 AES-256-GCM 加密存储，保存后不会明文回传。"
          >
            <div className="ui-form-grid">
              <label className="field">
                <span>请求超时（1–20 秒）</span>
                <input
                  type="number"
                  min={1}
                  max={20}
                  step={0.5}
                  value={mcpForm.timeoutSeconds}
                  onChange={(event) =>
                    setMcpForm((prev) => ({ ...prev, timeoutSeconds: Number(event.target.value) || 8 }))
                  }
                />
              </label>
              <div className="field">
                <span>常用超时预设</span>
                <div className="ui-segmented" role="group" aria-label="超时预设">
                  {mcpTimeoutPresets.map((sec) => (
                    <button
                      key={sec}
                      type="button"
                      className={`ui-segmented-btn${mcpForm.timeoutSeconds === sec ? " is-active" : ""}`}
                      onClick={() => setMcpForm((prev) => ({ ...prev, timeoutSeconds: sec }))}
                    >
                      {sec}s
                    </button>
                  ))}
                </div>
              </div>
            </div>

            <Switch
              id="mcp-auth-switch"
              checked={mcpForm.useAuth}
              onChange={(checked) =>
                setMcpForm((prev) => ({
                  ...prev,
                  useAuth: checked,
                  clearAuth: !checked && prev.hasExistingSecret,
                }))
              }
              label="携带鉴权 Header"
              description="若远程 MCP 服务要求 Bearer Token 或 API Key，请开启并填写请求头。"
            />

            {mcpForm.useAuth ? (
              <div className="ui-form-grid">
                <label className="field">
                  <span>Header 名称</span>
                  <input
                    type="text"
                    required={!mcpForm.clearAuth}
                    placeholder="Authorization 或 X-API-Key"
                    value={mcpForm.authHeaderName}
                    onChange={(event) =>
                      setMcpForm((prev) => ({ ...prev, authHeaderName: event.target.value }))
                    }
                  />
                </label>
                <label className="field">
                  <span>
                    Token{mcpForm.id && mcpForm.hasExistingSecret ? "（留空保留原加密密钥）" : ""}
                  </span>
                  <input
                    type="password"
                    autoComplete="new-password"
                    required={!mcpForm.id && !mcpForm.clearAuth}
                    placeholder={mcpForm.hasExistingSecret ? "已存储掩码密钥，输入新值可覆盖" : "Bearer ..."}
                    value={mcpForm.authToken}
                    onChange={(event) =>
                      setMcpForm((prev) => ({ ...prev, authToken: event.target.value }))
                    }
                  />
                </label>
                {mcpForm.id && mcpForm.hasExistingSecret ? (
                  <label className="memory-deleted-toggle ui-form-span-2">
                    <input
                      type="checkbox"
                      checked={mcpForm.clearAuth}
                      onChange={(event) =>
                        setMcpForm((prev) => ({ ...prev, clearAuth: event.target.checked }))
                      }
                    />
                    清除已有鉴权凭据
                  </label>
                ) : null}
              </div>
            ) : null}
          </FormCard>

          <FormCard
            step={3}
            title="连接预检与只读工具发现"
            description="保存前可先测试连通性，查看哪些工具通过两层只读门禁、哪些被自动拦截。"
            action={
              <button
                className="button button-secondary button-compact"
                type="button"
                disabled={mcpBusy}
                onClick={() => void handleTestDraftMCP()}
              >
                {mcpBusy ? <LoaderCircle size={13} className="spin" /> : <Wrench size={13} />}
                立即预检
              </button>
            }
          >
            {draftTestResult ? (
              <div className="extension-test-preview" role="status">
                <div className="extension-test-head">
                  <span
                    className={`status-badge ${
                      draftTestResult.status === "ok"
                        ? "status-success"
                        : draftTestResult.status === "empty"
                          ? "status-neutral"
                          : "status-running"
                    }`}
                  >
                    预检结果：{mcpStatusLabels[draftTestResult.status] || draftTestResult.status}
                  </span>
                  <small className="muted">
                    放行 {draftTestResult.allowedCount} 项 · 拦截 {draftTestResult.blockedCount} 项
                  </small>
                </div>
                <p>{draftTestResult.message}</p>
                {draftTestResult.discoveredTools.length ? (
                  <div className="tag-row">
                    {draftTestResult.discoveredTools.map((tool) => (
                      <span
                        key={tool.name}
                        className={tool.readOnlyAllowed ? "tag-allowed" : "tag-blocked"}
                      >
                        {tool.name}
                        {tool.readOnlyAllowed ? " · 只读通过" : " · 已拦截"}
                      </span>
                    ))}
                  </div>
                ) : null}
              </div>
            ) : (
              <p className="muted extension-preview-hint">
                填写上方的 Streamable HTTP Endpoint 后，点击下方「测试连接并发现工具」即可在这里预览发现的工具清单。
              </p>
            )}
          </FormCard>
        </Drawer>
      ) : null}

      {subFormOpen ? (
        <Drawer
          title={subForm.editingName ? `编辑子代理 · ${subForm.editingName}` : "新建自定义只读子代理"}
          subtitle="主规划模型按需委托只读任务；执行过程隔离在子代理内，严禁写库或嵌套调用。"
          icon={<Bot size={18} />}
          size="lg"
          busy={subBusy}
          closeLabel="关闭子代理表单"
          className="extension-drawer"
          onClose={() => setSubFormOpen(false)}
          onSubmit={(event) => void handleSaveSubagent(event)}
          footerMeta={
            <span>
              已绑定 {subForm.allowedTools.length} 个只读工具 · 最多 {subForm.maxSteps} 步
            </span>
          }
          footerActions={
            <>
              <button
                className="button button-ghost"
                type="button"
                disabled={subBusy}
                onClick={() => setSubFormOpen(false)}
              >
                取消
              </button>
              <button className="button button-primary" type="submit" disabled={subBusy}>
                {subBusy ? <LoaderCircle size={15} className="spin" /> : <Save size={15} />}
                保存子代理
              </button>
            </>
          }
        >
          {subFormError ? <ErrorNotice message={subFormError} /> : null}

          <FormCard
            step={1}
            title="角色与触发职责"
            description="主规划会根据名称和触发职责描述判断什么时候将该专家子代理纳入执行。"
            action={
              !subForm.editingName ? (
                <div className="extension-template-chips">
                  {subagentTemplates.map((tpl) => (
                    <button
                      key={tpl.name}
                      type="button"
                      className="button button-ghost button-compact"
                      onClick={() =>
                        setSubForm((prev) => ({
                          ...prev,
                          name: prev.name || tpl.name,
                          displayName: tpl.displayName,
                          description: tpl.description,
                          systemPrompt: tpl.systemPrompt,
                        }))
                      }
                    >
                      <Sparkles size={13} />
                      {tpl.label}
                    </button>
                  ))}
                </div>
              ) : undefined
            }
          >
            <div className="ui-form-grid">
              <label className="field">
                <span>唯一标识（小写字母/数字/_）</span>
                <input
                  type="text"
                  required
                  disabled={Boolean(subForm.editingName)}
                  pattern="[a-z0-9_]{2,48}"
                  placeholder="例如 yogurt_scout"
                  value={subForm.name}
                  onChange={(event) => setSubForm((prev) => ({ ...prev, name: event.target.value }))}
                />
              </label>
              <label className="field">
                <span>显示名称</span>
                <input
                  type="text"
                  required
                  maxLength={64}
                  placeholder="例如 酸奶配料比较专员"
                  value={subForm.displayName}
                  onChange={(event) => setSubForm((prev) => ({ ...prev, displayName: event.target.value }))}
                />
              </label>
              <div className="field ui-form-span-2">
                <div className="ui-field-head">
                  <label htmlFor="subagent-description-input">
                    触发职责说明（10–400 字，供主规划判断何时委托）
                  </label>
                  <small className="ui-char-count" aria-hidden="true">
                    {subForm.description.length} / 400
                  </small>
                </div>
                <input
                  id="subagent-description-input"
                  type="text"
                  required
                  minLength={10}
                  maxLength={400}
                  placeholder="例如：对比市售酸奶或代餐配料表的只读专家，区分库内资料与网络线索。"
                  value={subForm.description}
                  onChange={(event) => setSubForm((prev) => ({ ...prev, description: event.target.value }))}
                />
              </div>
              <label className="field">
                <span>最大执行步数（1–6）</span>
                <input
                  type="number"
                  min={1}
                  max={6}
                  value={subForm.maxSteps}
                  onChange={(event) =>
                    setSubForm((prev) => ({ ...prev, maxSteps: Number(event.target.value) || 4 }))
                  }
                />
              </label>
              <div className="field">
                <span>步数快选</span>
                <div className="ui-segmented" role="group" aria-label="最大执行步数快选">
                  {[1, 2, 3, 4, 5, 6].map((step) => (
                    <button
                      key={step}
                      type="button"
                      className={`ui-segmented-btn${subForm.maxSteps === step ? " is-active" : ""}`}
                      onClick={() => setSubForm((prev) => ({ ...prev, maxSteps: step }))}
                    >
                      {step} 步
                    </button>
                  ))}
                </div>
              </div>
            </div>

            <Switch
              id="subagent-enabled-switch"
              checked={subForm.enabled}
              onChange={(checked) => setSubForm((prev) => ({ ...prev, enabled: checked }))}
              label="启用该自定义子代理"
              description="开启后可在对话页「扩展与子代理」胶囊里按轮次授权启用。"
            />
          </FormCard>

          <FormCard
            step={2}
            title="系统提示词"
            description="定义子代理的分析口径与安全规范；保存时会自动校验是否越权要求医疗处方或写操作。"
          >
            <div className="field">
              <div className="ui-field-head">
                <label htmlFor="subagent-prompt-input">
                  子代理系统提示词（20–4000 字，保存前需通过安全红线校验）
                </label>
                <small className="ui-char-count" aria-hidden="true">
                  {subForm.systemPrompt.length} / 4000
                </small>
              </div>
              <textarea
                id="subagent-prompt-input"
                rows={5}
                required
                minLength={20}
                maxLength={4000}
                placeholder="你是只读配料分析助手，严格避开用户过敏原与忌口，不编造营养数值。"
                value={subForm.systemPrompt}
                onChange={(event) => setSubForm((prev) => ({ ...prev, systemPrompt: event.target.value }))}
              />
            </div>
          </FormCard>

          <FormCard
            step={3}
            title="绑定只读工具白名单"
            description="仅可选站内只读工具、联网研究与已放行的外部只读 MCP。"
            action={
              <div className="memory-card-actions">
                <span className="status-badge status-success">
                  已选 {subForm.allowedTools.length} 项
                </span>
                {subForm.allowedTools.length > 0 ? (
                  <button
                    type="button"
                    className="button button-ghost button-compact"
                    onClick={() => setSubForm((prev) => ({ ...prev, allowedTools: [] }))}
                  >
                    清空
                  </button>
                ) : null}
              </div>
            }
          >
            <div className="extension-tool-filter">
              <Search size={14} aria-hidden="true" />
              <input
                type="search"
                aria-label="筛选可绑定工具"
                placeholder="按工具名或分组筛选…"
                value={subToolQuery}
                onChange={(event) => setSubToolQuery(event.target.value)}
              />
            </div>

            <div className="extension-tool-groups">
              {builtinToolsGrouped.map(([groupName, items]) => (
                <div className="extension-tool-group" key={groupName}>
                  <small>{groupName}</small>
                  <div className="extension-tool-grid">
                    {items.map((tool) => {
                      const checked = subForm.allowedTools.includes(tool.name);
                      return (
                        <label
                          className={`extension-tool-option${checked ? " is-selected" : ""}`}
                          key={tool.name}
                        >
                          <input
                            type="checkbox"
                            checked={checked}
                            onChange={(event) => {
                              const next = event.target.checked
                                ? Array.from(new Set([...subForm.allowedTools, tool.name]))
                                : subForm.allowedTools.filter((item) => item !== tool.name);
                              setSubForm((prev) => ({ ...prev, allowedTools: next }));
                            }}
                          />
                          <div>
                            <strong>{tool.label}</strong>
                            <small>{tool.name}</small>
                          </div>
                        </label>
                      );
                    })}
                  </div>
                </div>
              ))}
              {filteredExternalMcpTools.length ? (
                <div className="extension-tool-group">
                  <small>外部只读 MCP 工具</small>
                  <div className="extension-tool-grid">
                    {filteredExternalMcpTools.map((tool) => {
                      const checked = subForm.allowedTools.includes(tool.fullName);
                      return (
                        <label
                          className={`extension-tool-option${checked ? " is-selected" : ""}`}
                          key={tool.fullName}
                        >
                          <input
                            type="checkbox"
                            checked={checked}
                            onChange={(event) => {
                              const next = event.target.checked
                                ? Array.from(new Set([...subForm.allowedTools, tool.fullName]))
                                : subForm.allowedTools.filter((item) => item !== tool.fullName);
                              setSubForm((prev) => ({ ...prev, allowedTools: next }));
                            }}
                          />
                          <div>
                            <strong>{tool.serverDisplayName} · {tool.name}</strong>
                            <small>{tool.fullName}</small>
                          </div>
                        </label>
                      );
                    })}
                  </div>
                </div>
              ) : null}
              {!builtinToolsGrouped.length && !filteredExternalMcpTools.length ? (
                <p className="muted">没有匹配的只读工具，请更换筛选关键词。</p>
              ) : null}
            </div>
          </FormCard>
        </Drawer>
      ) : null}
    </div>
  );
}
