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
  ShieldAlert,
  ShieldCheck,
  Trash2,
  Wrench,
  X,
} from "lucide-react";
import { ErrorNotice, LoadingState } from "../../components/Common";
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
  const [mcpBusy, setMcpBusy] = useState(false);
  const [draftTestResult, setDraftTestResult] = useState<MCPConnectionTestResult | null>(null);
  const [toolSelections, setToolSelections] = useState<Record<string, string[]>>({});
  const [serverBusyId, setServerBusyId] = useState<string | null>(null);

  const [subFormOpen, setSubFormOpen] = useState(false);
  const [subForm, setSubForm] = useState<SubagentFormState>(emptySubagentForm);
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
    const groups = new Map<string, Array<{ name: string; label: string }>>();
    for (const item of groupedTools?.selectableSubagentTools.builtin ?? []) {
      const bucket = groups.get(item.group) ?? [];
      bucket.push({ name: item.name, label: item.label });
      groups.set(item.group, bucket);
    }
    return Array.from(groups.entries());
  }, [groupedTools]);

  const openCreateMCP = () => {
    setMcpForm(emptyMCPForm);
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
    setDraftTestResult(null);
    setMcpFormOpen(true);
  };

  const handleTestDraftMCP = async () => {
    if (!mcpForm.endpoint.trim()) {
      setError("请先填写远程 Streamable HTTP MCP 地址。");
      return;
    }
    setMcpBusy(true);
    setError(null);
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
      setError(caught instanceof Error ? caught.message : "连接测试失败");
    } finally {
      setMcpBusy(false);
    }
  };

  const handleSaveMCP = async (event: React.FormEvent) => {
    event.preventDefault();
    setMcpBusy(true);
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
        setNotice(`已添加自定义只读 MCP「${mcpForm.displayName}」，请点击「测试连接并发现工具」拉取可用工具。`);
      }
      setMcpFormOpen(false);
      await load();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "保存自定义 MCP 失败");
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
    setSubFormOpen(true);
  };

  const handleSaveSubagent = async (event: React.FormEvent) => {
    event.preventDefault();
    setSubBusy(true);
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
      setError(caught instanceof Error ? caught.message : "保存子代理失败");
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
            <button className="button button-primary button-compact" type="button" onClick={openCreateMCP}>
              <Plus size={14} />
              新增只读 MCP
            </button>
          </div>
        </div>

        {mcpFormOpen ? (
          <form className="extension-form-card" onSubmit={(event) => void handleSaveMCP(event)}>
            <div className="extension-form-header">
              <strong>{mcpForm.id ? "编辑自定义只读 MCP" : "新增自定义只读 MCP"}</strong>
              <button
                className="icon-button"
                type="button"
                aria-label="关闭 MCP 表单"
                onClick={() => setMcpFormOpen(false)}
              >
                <X size={16} />
              </button>
            </div>
            <div className="extension-form-grid">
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
              <label className="field extension-span-2">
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
              <div className="field extension-checkbox-field">
                <span>启用状态与鉴权</span>
                <div className="memory-card-actions">
                  <label className="memory-deleted-toggle">
                    <input
                      type="checkbox"
                      checked={mcpForm.enabled}
                      onChange={(event) =>
                        setMcpForm((prev) => ({ ...prev, enabled: event.target.checked }))
                      }
                    />
                    启用该服务器
                  </label>
                  <label className="memory-deleted-toggle">
                    <input
                      type="checkbox"
                      checked={mcpForm.useAuth}
                      onChange={(event) =>
                        setMcpForm((prev) => ({
                          ...prev,
                          useAuth: event.target.checked,
                          clearAuth: !event.target.checked && prev.hasExistingSecret,
                        }))
                      }
                    />
                    携带鉴权 Header
                  </label>
                </div>
              </div>
              {mcpForm.useAuth ? (
                <>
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
                    <label className="memory-deleted-toggle extension-span-2">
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
                </>
              ) : null}
            </div>

            {draftTestResult ? (
              <div className="extension-test-preview" role="status">
                <strong>
                  预检结果：{mcpStatusLabels[draftTestResult.status] || draftTestResult.status}
                </strong>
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
            ) : null}

            <div className="modal-actions">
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
            </div>
          </form>
        ) : null}

        {!servers.length ? (
          <p className="muted">暂未配置自定义只读 MCP Server。可点击右上角新增并自动发现外部只读工具。</p>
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
                              <label className="extension-tool-option" key={tool.name}>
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
            <button className="button button-primary button-compact" type="button" onClick={openCreateSubagent}>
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

        {subFormOpen ? (
          <form className="extension-form-card" onSubmit={(event) => void handleSaveSubagent(event)}>
            <div className="extension-form-header">
              <strong>{subForm.editingName ? `编辑子代理 · ${subForm.editingName}` : "新建自定义只读子代理"}</strong>
              <button
                className="icon-button"
                type="button"
                aria-label="关闭子代理表单"
                onClick={() => setSubFormOpen(false)}
              >
                <X size={16} />
              </button>
            </div>
            <div className="extension-form-grid">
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
              <label className="field extension-span-2">
                <span>触发职责说明（10–400 字，供主规划判断何时委托）</span>
                <input
                  type="text"
                  required
                  minLength={10}
                  maxLength={400}
                  placeholder="例如：对比市售酸奶或代餐配料表的只读专家，区分库内资料与网络线索。"
                  value={subForm.description}
                  onChange={(event) => setSubForm((prev) => ({ ...prev, description: event.target.value }))}
                />
              </label>
              <label className="field extension-span-2">
                <span>子代理系统提示词（20–4000 字，保存前需通过安全红线校验）</span>
                <textarea
                  rows={3}
                  required
                  minLength={20}
                  maxLength={4000}
                  placeholder="你是只读配料分析助手，严格避开用户过敏原与忌口，不编造营养数值。"
                  value={subForm.systemPrompt}
                  onChange={(event) => setSubForm((prev) => ({ ...prev, systemPrompt: event.target.value }))}
                />
              </label>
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
              <div className="field extension-checkbox-field">
                <span>启用控制</span>
                <label className="memory-deleted-toggle">
                  <input
                    type="checkbox"
                    checked={subForm.enabled}
                    onChange={(event) => setSubForm((prev) => ({ ...prev, enabled: event.target.checked }))}
                  />
                  启用该自定义子代理
                </label>
              </div>
              <div className="field extension-span-2">
                <span>绑定只读工具白名单（仅可选站内只读工具、联网研究与已放行的外部只读 MCP）</span>
                <div className="extension-tool-groups">
                  {builtinToolsGrouped.map(([groupName, items]) => (
                    <div className="extension-tool-group" key={groupName}>
                      <small>{groupName}</small>
                      <div className="extension-tool-grid">
                        {items.map((tool) => (
                          <label className="extension-tool-option" key={tool.name}>
                            <input
                              type="checkbox"
                              checked={subForm.allowedTools.includes(tool.name)}
                              onChange={(event) => {
                                const next = event.target.checked
                                  ? [...subForm.allowedTools, tool.name]
                                  : subForm.allowedTools.filter((item) => item !== tool.name);
                                setSubForm((prev) => ({ ...prev, allowedTools: next }));
                              }}
                            />
                            <div>
                              <strong>{tool.label}</strong>
                              <small>{tool.name}</small>
                            </div>
                          </label>
                        ))}
                      </div>
                    </div>
                  ))}
                  {groupedTools?.selectableSubagentTools.externalMcp.length ? (
                    <div className="extension-tool-group">
                      <small>外部只读 MCP 工具</small>
                      <div className="extension-tool-grid">
                        {groupedTools.selectableSubagentTools.externalMcp.map((tool) => (
                          <label className="extension-tool-option" key={tool.fullName}>
                            <input
                              type="checkbox"
                              checked={subForm.allowedTools.includes(tool.fullName)}
                              onChange={(event) => {
                                const next = event.target.checked
                                  ? [...subForm.allowedTools, tool.fullName]
                                  : subForm.allowedTools.filter((item) => item !== tool.fullName);
                                setSubForm((prev) => ({ ...prev, allowedTools: next }));
                              }}
                            />
                            <div>
                              <strong>{tool.serverDisplayName} · {tool.name}</strong>
                              <small>{tool.fullName}</small>
                            </div>
                          </label>
                        ))}
                      </div>
                    </div>
                  ) : null}
                </div>
              </div>
            </div>
            <div className="modal-actions">
              <button className="button button-secondary" type="button" onClick={() => setSubFormOpen(false)}>
                取消
              </button>
              <button className="button button-primary" type="submit" disabled={subBusy}>
                {subBusy ? <LoaderCircle size={15} className="spin" /> : <Save size={15} />}
                保存子代理
              </button>
            </div>
          </form>
        ) : null}

        {customSubagents.length ? (
          <ul className="memory-list">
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
          <p className="muted">尚未创建自定义子代理；需要特定研究流程时可点击右上角新建。</p>
        )}
      </section>
    </div>
  );
}
