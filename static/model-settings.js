"use strict";

(() => {
  function providerStatusMeta(connection) {
    if (!connection) return { text: "未配置", cls: "tag" };
    if (connection.verified) return { text: "已连通", cls: "tag tag-ok" };
    return { text: "待测试", cls: "tag tag-warn" };
  }

  function formatProviderSummary(meta, connection) {
    if (!connection) return meta.hint || "填写该服务商的 API 密钥和模型名称。";
    const parts = [`模型：${connection.model}`, `密钥：${connection.key_hint || "****"}`];
    if (connection.provider === "qwen") {
      const platform = connection.service_platform === "bailian" ? "阿里云百炼" : "QwenCloud";
      parts.push(`${platform}（${connection.service_region}）`);
    }
    if (!connection.verified) parts.push("需先点击「测试连接」后才能启用");
    return parts.join(" · ");
  }

  function create(deps) {
    const { api, el, button, heading, row, notice, showToast, refreshCapabilities, switchView } = deps;
    let expandedProvider = null;

    function buildEditor(meta, existing, onUpdated) {
      const form = el("form", { class: "model-editor-form" });
      const errorBox = el("p", { class: "form-error", role: "alert", hidden: "" });
      const fields = [];

      let platformSelect = null;
      let regionSelect = null;
      if (meta.id === "qwen") {
        platformSelect = el("select", { name: "service_platform" }, (meta.platforms || []).map((p) => {
          const opt = el("option", { value: p.id, text: p.label });
          if ((existing?.service_platform || "bailian") === p.id) opt.selected = true;
          return opt;
        }));
        const regions = meta.regions || { "cn-beijing": "北京" };
        regionSelect = el("select", { name: "service_region" }, Object.entries(regions).map(([id, label]) => {
          const opt = el("option", { value: id, text: `${label} (${id})` });
          if ((existing?.service_region || "cn-beijing") === id) opt.selected = true;
          return opt;
        }));
        const syncBailianRegion = () => {
          if (platformSelect.value === "bailian") {
            regionSelect.value = "cn-beijing";
            regionSelect.disabled = true;
          } else {
            regionSelect.disabled = false;
          }
        };
        platformSelect.addEventListener("change", syncBailianRegion);
        syncBailianRegion();
        fields.push(el("label", {}, ["所属平台", platformSelect]));
        fields.push(el("label", {}, ["服务地区", regionSelect]));
      }

      const keyInput = el("input", {
        name: "api_key",
        type: "password",
        autocomplete: "off",
        maxlength: "4096",
        placeholder: existing ? "留空则继续使用已保存的密钥" : "粘贴你的 API 密钥（如 sk-...）",
        ...(existing ? {} : { required: "" }),
      });
      fields.push(el("label", {}, [existing ? "API 密钥（留空不改）" : "API 密钥", keyInput]));

      let modelInput;
      if (meta.id === "qwen" && Array.isArray(meta.supported_models) && meta.supported_models.length) {
        modelInput = el("select", { name: "model", required: "" }, meta.supported_models.map((id) => {
          const opt = el("option", { value: id, text: id });
          if ((existing?.model || meta.default_model) === id) opt.selected = true;
          return opt;
        }));
        fields.push(el("label", {}, ["模型名称", modelInput]));
      } else {
        modelInput = el("input", {
          name: "model",
          type: "text",
          required: "",
          maxlength: "200",
          autocomplete: "off",
          placeholder: meta.default_model ? `例如：${meta.default_model}` : "填写官方模型 ID",
        });
        modelInput.value = existing?.model || meta.default_model || "";
        const modelRow = el("div", { class: "model-input-row" }, [modelInput]);
        const discoveredList = el("div", { class: "discovered-models", hidden: "" });
        if (meta.supports_model_list) {
          const fetchBtn = button("拉取模型列表", async () => {
            errorBox.hidden = true;
            try {
              const res = await api("/api/model-settings/models", {
                method: "POST",
                body: { provider: meta.id, api_key: keyInput.value.trim() },
              });
              const models = Array.isArray(res.models) ? res.models : [];
              if (!models.length) {
                showToast("服务商未返回可用模型列表，请手动填写模型名。", true);
                return;
              }
              discoveredList.replaceChildren(
                el("small", { class: "muted", text: `点选填入模型（共 ${models.length} 个）：` }),
                el("div", { class: "model-chips" }, models.slice(0, 30).map((name) => {
                  const chip = el("button", { type: "button", class: "model-chip", text: name });
                  chip.addEventListener("click", () => {
                    modelInput.value = name;
                    showToast(`已填入 ${name}`);
                  });
                  return chip;
                }))
              );
              discoveredList.hidden = false;
            } catch (err) {
              errorBox.textContent = err.message || "读取模型列表失败。";
              errorBox.hidden = false;
            }
          });
          modelRow.append(fetchBtn);
        }
        fields.push(el("label", {}, ["模型名称", modelRow]), discoveredList);
      }

      const saveBtn = el("button", { type: "submit", class: "button primary", text: "保存配置" });
      const cancelBtn = el("button", { type: "button", class: "text-button", text: "收起" });
      cancelBtn.addEventListener("click", () => {
        expandedProvider = null;
        void onUpdated();
      });

      form.addEventListener("submit", async (event) => {
        event.preventDefault();
        if (saveBtn.disabled) return;
        saveBtn.disabled = true;
        errorBox.hidden = true;
        try {
          const body = {
            provider: meta.id,
            model: modelInput.value.trim(),
            api_key: keyInput.value.trim(),
            service_region: regionSelect ? regionSelect.value : (meta.default_region || "local-development"),
            service_platform: platformSelect ? platformSelect.value : "",
          };
          await api("/api/model-settings/connections", { method: "POST", body });
          expandedProvider = null;
          showToast(`${meta.label} 配置已保存，请点击「测试连接」验证可用`);
          await refreshCapabilities().catch(() => {});
          await onUpdated();
        } catch (err) {
          errorBox.textContent = err.message || "保存失败，请检查填写信息。";
          errorBox.hidden = false;
        } finally {
          saveBtn.disabled = false;
        }
      });

      form.append(...fields, errorBox, el("div", { class: "model-editor-actions" }, [saveBtn, cancelBtn]));
      return form;
    }

    async function renderPage() {
      const data = await api("/api/model-settings");
      const reload = () => switchView("models");
      const byProvider = new Map((data.connections || []).map((item) => [item.provider, item]));
      const nodes = [
        heading("模型与密钥", (data.server_available ? "默认模型可直接使用。" : "默认模型暂不可用。") +
          "使用个人 API 密钥时，费用由服务商向你收取。"),
      ];

      // 1. Mode switch & roster card
      const usingPersonal = data.mode === "personal";
      const serverNames = (data.server_members || [])
        .filter((m) => m.ready)
        .map((m) => m.provider_label || m.provider)
        .join("、");
      const serverDesc = data.server_available
        ? `可用模型 · ${serverNames || "已就绪"}`
        : "默认模型暂不可用。可以使用自己的密钥。";

      const personalDesc = data.personal_ready_count >= 2
        ? `已有 ${data.personal_ready_count} 个个人服务商测试通过，可以随时切换使用。`
        : data.personal_ready_count === 1 ? "可用 Low 快速回答。再接入一个服务商可开启讨论。" : "在下方接入并测试一个服务商即可使用。";

      const useServerBtn = button(
        usingPersonal ? "切回服务器默认" : data.server_available ? "正在使用默认模型" : "服务器未配置",
        async () => {
          await api("/api/model-settings/team", { method: "POST", body: { mode: "server" } });
          await refreshCapabilities().catch(() => {});
          showToast("已切换为服务器默认模型");
          await reload();
        },
        !usingPersonal && data.server_available ? "button primary" : "button"
      );
      if (!usingPersonal) useServerBtn.disabled = true;

      const usePersonalBtn = button(
        usingPersonal ? "正在使用我的密钥" : "改用我自己的密钥",
        async () => {
          const picked = data.selected_providers && data.selected_providers.length >= 1
            ? data.selected_providers : undefined;
          await api("/api/model-settings/team", {
            method: "POST",
            body: { mode: "personal", ...(picked ? { selected_providers: picked } : {}) },
          });
          await refreshCapabilities().catch(() => {});
          showToast("已切换为使用你自己的 API 密钥");
          await reload();
        },
        usingPersonal ? "button primary" : "button"
      );
      if (usingPersonal || !data.personal_ready_count) usePersonalBtn.disabled = true;

      const modeCardChildren = [
        row("服务器默认模型", serverDesc, useServerBtn),
        row("我自己的 API 密钥", personalDesc, usePersonalBtn),
      ];

      const verifiedList = (data.connections || []).filter((c) => c.verified);
      if (verifiedList.length >= 2) {
        const chosenSet = new Set(
          (data.selected_providers && data.selected_providers.length >= 1)
            ? data.selected_providers
            : verifiedList.slice(0, 3).map((c) => c.provider)
        );
        const picker = el("div", { class: "model-roster-picker" }, [
          el("strong", { text: "选择个人模型（选 1 至 3 个）" }),
          el("div", { class: "model-roster-options" }, verifiedList.map((conn) => {
            const box = el("input", { type: "checkbox", value: conn.provider });
            box.checked = chosenSet.has(conn.provider);
            box.addEventListener("change", () => {
              if (box.checked) chosenSet.add(conn.provider);
              else chosenSet.delete(conn.provider);
            });
            return el("label", { class: "participant-option" }, [
              box,
              `${conn.provider_label} · ${conn.model}`,
            ]);
          })),
          button("保存组合并启用我的密钥", async () => {
            const selected = Array.from(chosenSet);
            if (!selected.length || selected.length > 3) {
              showToast("请选择 1 至 3 个不同的已连通服务商。", true);
              return;
            }
            await api("/api/model-settings/team", {
              method: "POST",
              body: { mode: "personal", selected_providers: selected },
            });
            await refreshCapabilities().catch(() => {});
            showToast("个人模型已保存并启用");
            await reload();
          }, "button primary"),
        ]);
        modeCardChildren.push(picker);
      }

      nodes.push(el("section", { class: "card" }, modeCardChildren));

      // 2. Per-provider key management cards
      nodes.push(el("h2", { class: "section-title", text: "我的服务商密钥" }));
      const providerRows = (data.providers || []).map((meta) => {
        const existing = byProvider.get(meta.id) || null;
        const badge = providerStatusMeta(existing);
        const actions = el("div", { class: "model-row-actions" });

        const editBtn = button(existing ? "修改" : "填写密钥", () => {
          expandedProvider = expandedProvider === meta.id ? null : meta.id;
          return reload();
        }, existing ? "button" : "button primary");
        actions.append(editBtn);

        if (existing) {
          const verifyBtn = button(existing.verified ? "重新测试" : "测试连接", async () => {
            const ok = window.confirm(
              `将向 ${meta.label}（${existing.model}）发送 1 条极短的测试消息，按你自己的账号计费。确定现在测试吗？`
            );
            if (!ok) return;
            await api(`/api/model-settings/connections/${encodeURIComponent(meta.id)}/verify`, {
              method: "POST",
              body: { confirm_cost: true },
            });
            await refreshCapabilities().catch(() => {});
            showToast(`${meta.label} 连接测试通过！`);
            await reload();
          });
          const removeBtn = button("删除", async () => {
            const last = usingPersonal && !verifiedList.some(other => other.provider !== meta.id);
            const ok = window.confirm(`确认删除 ${meta.label} 的个人密钥？` +
              (last ? "删除后将切回默认模型，下次发送仍需确认。" : ""));
            if (!ok) return;
            await api(`/api/model-settings/connections/${encodeURIComponent(meta.id)}`, {
              method: "DELETE",
            });
            if (expandedProvider === meta.id) expandedProvider = null;
            await refreshCapabilities().catch(() => {});
            showToast(`已删除 ${meta.label} 密钥`);
            await reload();
          }, "text-button");
          actions.append(verifyBtn, removeBtn);
        }

        const header = el("div", { class: "list-row" }, [
          el("div", {}, [
            el("h3", {class: "provider-heading"}, [
              deps.avatar?.(meta.id), document.createTextNode(meta.label + " "),
              el("span", { class: badge.cls, text: badge.text }),
            ]),
            el("p", { text: formatProviderSummary(meta, existing) }),
          ]),
          actions,
        ]);

        if (expandedProvider === meta.id) {
          return el("div", { class: "model-provider-block" }, [header, buildEditor(meta, existing, reload)]);
        }
        return el("div", { class: "model-provider-block" }, [header]);
      });

      nodes.push(el("section", { class: "card" }, providerRows));
      nodes.push(notice("安全说明：你填写的密钥会加密保存，仅用于你的账号发起对话，页面不会再次显示完整密钥；注销账号时会自动彻底清除。"));
      return nodes;
    }

    return { renderPage };
  }

  const exported = { create, providerStatusMeta, formatProviderSummary };
  if (typeof module !== "undefined" && module.exports) module.exports = exported;
  if (typeof window !== "undefined") window.RoundtableModelSettings = exported;
})();
