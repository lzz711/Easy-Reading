export function installModelSettings({api,getStatus,onSaved}) {
  const dialog = document.querySelector('#model-settings-dialog');
  const form = dialog.querySelector('form');
  const service = document.querySelector('#model-settings-service');
  const url = document.querySelector('#model-settings-url');
  const model = document.querySelector('#model-settings-model');
  const jsonMode = document.querySelector('#model-settings-json');
  const keyLabel = document.querySelector('#model-settings-key-label');
  const key = document.querySelector('#model-settings-key');
  const status = document.querySelector('#model-settings-status');
  const test = document.querySelector('#model-settings-test');
  const save = document.querySelector('#model-settings-save');
  let options = {};
  let token;
  let busy = false;
  let afterSave;

  function setBusy(value) {
    busy = value;
    for (const control of [test,service,url,model,jsonMode,key]) control.disabled = value;
    test.disabled = value || Boolean(token);
    save.disabled = value;
    save.textContent = token ? '保存' : '测试并保存';
  }

  function updateKeyRequirement() {
    let optional = options[service.value]?.key_optional || false;
    if (service.value === 'custom' && url.value) {
      try {
        const address = new URL(url.value);
        optional = address.protocol === 'http:' && ['127.0.0.1','localhost','[::1]'].includes(address.hostname);
      } catch { /* Native form validation describes malformed URLs. */ }
    }
    key.required = !optional;
    keyLabel.textContent = optional ? 'API Key（本地服务可留空）' : 'API Key';
  }

  function showService(active = {}, activeModel) {
    const preset = options[service.value] || {};
    url.value = active.base_url || preset.base_url || '';
    url.readOnly = Boolean(preset.base_url && !preset.editable_url);
    model.value = activeModel || preset.model || '';
    model.placeholder = service.value === 'ollama' ? '输入已安装的模型名' : '填写服务商提供的模型 ID';
    jsonMode.checked = active.json_mode ?? preset.json_mode ?? false;
    key.value = '';
    updateKeyRequirement();
  }

  function open(callback) {
    if (dialog.open || busy) return;
    const current = getStatus();
    options = current.model_options || {};
    service.replaceChildren(...Object.entries(options).map(([id,preset])=>new Option(preset.label,id)));
    const active = current.model_connection;
    const label = active && options[active.service]?.label;
    document.querySelector('#model-settings-current').textContent = current.model_configured
      ? ['当前配置', label, current.model].filter(Boolean).join(' · ') : '尚未配置模型';
    service.value = active?.service || 'deepseek';
    showService(active || {}, active ? current.model : undefined);
    afterSave = callback;
    token = undefined;
    key.value = '';
    document.querySelector('#model-settings-advanced').open = false;
    status.textContent = '';
    setBusy(false);
    dialog.showModal();
  }

  for (const button of document.querySelectorAll('[data-open-model-settings]')) {
    button.addEventListener('click', () => open());
  }

  service.addEventListener('change', () => showService());
  url.addEventListener('input', updateKeyRequirement);
  form.addEventListener('input', () => {
    token = undefined;
    setBusy(false);
    status.textContent = '';
  });

  dialog.addEventListener('close', () => {
    key.value = '';
    token = undefined;
  });

  async function configure(saveRequested) {
    if (busy || (!token && !form.reportValidity())) return;
    setBusy(true);
    try {
      if (!token) {
        status.textContent = '正在测试连接…';
        const result = await api('/api/model/settings/test', {
          service:service.value,base_url:url.value.trim(),model:model.value.trim(),
          api_key:key.value.trim(),json_mode:jsonMode.checked
        });
        if (!dialog.open) return;
        token = result.token;
      }
      if (!saveRequested) {
        key.value = '';
        status.textContent = '连接成功，可以保存。';
        return;
      }
      status.textContent = '连接成功，正在保存…';
      const result = await api('/api/model/settings/save', {token});
      const callback = afterSave;
      dialog.close();
      onSaved(result.model_status);
      callback?.();
    } catch (error) {
      if (error.status === 409) token = undefined;
      if (dialog.open) status.textContent = error.message;
    } finally {
      setBusy(false);
    }
  }

  test.addEventListener('click', () => configure(false));
  form.addEventListener('submit', event => {
    event.preventDefault();
    configure(true);
  });
  return {open};
}
