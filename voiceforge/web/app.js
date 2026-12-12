/* Voiceforge 声音调试台：无构建、无外部依赖，同源调用 /v1/* 接口。 */

const state = {
  token: localStorage.getItem('voiceforge.token') || '',
  voices: [],
  edge: [],
  searchQuery: '',
  cloneMatch: '',
  cloneMatchRvc: false,
};

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

const esc = (value) =>
  String(value ?? '').replace(/[&<>"']/g, (ch) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]));

let toastTimer = 0;
function toast(message) {
  const box = $('#toast');
  box.textContent = message;
  box.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { box.hidden = true; }, 4200);
}

async function api(path, options = {}) {
  const headers = new Headers(options.headers || {});
  if (state.token) headers.set('Authorization', `Bearer ${state.token}`);
  const response = await fetch(path, { ...options, headers });
  if (!response.ok) {
    let message = `HTTP ${response.status}`;
    try {
      const data = await response.json();
      message = data?.error?.message || message;
      if (data?.error?.hint) message += `（${data.error.hint}）`;
    } catch (_) {
      /* 不是 JSON 就保留状态码 */
    }
    throw new Error(message);
  }
  return response;
}

function setBusy(button, busy, label) {
  if (!button) return;
  if (busy) {
    button.dataset.label = button.textContent;
    button.textContent = label || '处理中…';
    button.disabled = true;
  } else {
    button.textContent = button.dataset.label || button.textContent;
    button.disabled = false;
  }
}

function attachAudio(audio, blob, download, filename) {
  if (audio.dataset.url) URL.revokeObjectURL(audio.dataset.url);
  const url = URL.createObjectURL(blob);
  audio.dataset.url = url;
  audio.src = url;
  audio.hidden = false;
  audio.play().catch(() => { /* 浏览器可能拦截自动播放，用户点一下即可 */ });
  if (download) {
    download.href = url;
    download.download = filename || 'audio.wav';
    download.classList.remove('disabled');
  }
}

function headerText(headers, name) {
  const raw = headers.get(name);
  if (!raw) return '';
  try { return decodeURIComponent(raw); } catch (_) { return raw; }
}

/* ---------- 状态与音色 ---------- */

function renderChips(health) {
  const box = $('#chips');
  const backends = health.backends || {};
  const speech = backends.speech || {};
  const chips = [
    { text: `后端 ${ (backends.chain || []).join(' → ') || '未知' }` },
    { text: `音色 ${health.voices ?? 0}`, cls: '' },
    { text: speech.ffmpeg ? 'ffmpeg 可用' : 'ffmpeg 缺失', cls: speech.ffmpeg ? '' : 'warn' },
    { text: backends.edge ? 'Edge TTS 可用' : 'Edge TTS 不可用', cls: backends.edge ? '' : 'warn' },
  ];
  const asr = health.asr || {};
  chips.push({ text: asr.reachable ? 'ASR 在线' : `ASR ${asr.enabled ? '未启动' : '未启用'}`, cls: asr.reachable ? '' : 'muted' });
  box.innerHTML = chips.map((item) => `<span class="chip ${item.cls || ''}">${esc(item.text)}</span>`).join('');
}

async function loadHealth() {
  try {
    const health = await (await api('/health')).json();
    renderChips(health);
    $('#asr-hint').textContent = health.asr?.reachable
      ? `本地识别在线：${health.asr.model}（${health.asr.url}）`
      : `识别服务未在线。启用：py -3.14 -m voiceforge asr enable --yes`;
  } catch (error) {
    $('#chips').innerHTML = `<span class="chip warn">${esc(error.message)}</span>`;
  }
}

function fillVoiceOptions(select, current) {
  const profiles = state.voices.map(
    (voice) => `<option value="${esc(voice.id)}">${esc(voice.name)} · ${esc(voice.kind || 'profile')}</option>`
  );
  const edge = state.edge.map(
    (voice) => `<option value="${esc(voice.id)}">${esc(voice.label)} · edge</option>`
  );
  select.innerHTML =
    '<option value="">默认音色（跟随服务端）</option>' +
    (profiles.length ? `<optgroup label="音色档案">${profiles.join('')}</optgroup>` : '') +
    (edge.length ? `<optgroup label="Edge 内置">${edge.join('')}</optgroup>` : '');
  if (current && Array.from(select.options).some((option) => option.value === current)) {
    select.value = current;
  }
}

function fillConvertOptions(current) {
  const select = $('#convert-voice');
  const usable = state.voices.filter(
    (voice) => voice.ready && (voice.files?.model_pth || voice.files?.ref_audio),
  );
  select.innerHTML =
    '<option value="">选择目标音色（RVC 或参考音色）</option>' +
    usable
      .map((voice) => {
        const mode = voice.files?.model_pth ? 'RVC' : '参考音频';
        return `<option value="${esc(voice.id)}" data-mode="${mode}">${esc(voice.name)} · ${mode}</option>`;
      })
      .join('');
  if (current && Array.from(select.options).some((option) => option.value === current)) {
    select.value = current;
  }
  updateConvertMode();
}

function updateConvertMode() {
  const select = $('#convert-voice');
  const option = select.options[select.selectedIndex];
  const box = $('#convert-mode');
  if (!option || !option.value) {
    box.hidden = true;
    return;
  }
  const mode = option.dataset.mode || 'RVC';
  box.hidden = false;
  box.className = 'result';
  box.textContent =
    mode === 'RVC'
      ? `将使用 RVC 权重换声：${option.textContent}`
      : `该音色没有 RVC 权重，将自动走「语音识别 → 参考音色合成」：${option.textContent}`;
}

function renderVoiceList() {
  const list = $('#voice-list');
  $('#voice-count').textContent = state.voices.length
    ? `共 ${state.voices.length} 个音色档案`
    : '还没有音色档案，可先在上面用参考音频建一个';
  list.innerHTML = state.voices
    .map(
      (voice) => `
      <li>
        <span class="kind">${esc(voice.kind || 'profile')}</span>
        <div class="name">${esc(voice.name)}</div>
        <div class="sub">${esc(voice.character || '无描述')} · ${esc(voice.id)}</div>
        <div class="sub">${voice.ready ? '可用' : '未就绪'}${voice.files?.ref_audio ? ' · 有参考音频' : ''}${voice.files?.model_pth ? ' · 有 RVC 权重' : ''}</div>
        <div class="voice-actions">
          <button type="button" class="ghost small" data-voice-action="preview" data-voice-id="${esc(voice.id)}">试听</button>
          <button type="button" class="ghost small" data-voice-action="use" data-voice-id="${esc(voice.id)}">合成</button>
          <button type="button" class="ghost small" data-voice-action="delete" data-voice-id="${esc(voice.id)}">删除</button>
        </div>
      </li>`
    )
    .join('');
}

async function loadVoices() {
  try {
    const [voicesRes, edgeRes] = await Promise.all([
      api('/v1/voices'),
      api('/v1/edge-voices').catch(() => null),
    ]);
    const voices = await voicesRes.json();
    state.voices = voices.data || [];
    if (edgeRes) {
      const edge = await edgeRes.json();
      state.edge = edge.data || [];
    }
    renderVoiceList();
    fillVoiceOptions($('#synth-voice'), $('#synth-voice').value);
    fillConvertOptions($('#convert-voice').value);
  } catch (error) {
    toast(error.message);
  }
}

/* ---------- 语气与情绪参数 ---------- */

const emotionStyles = new Map();

async function loadSpeechOptions() {
  try {
    const [personasRes, emotionsRes] = await Promise.all([
      api('/v1/personas'),
      api('/v1/emotions'),
    ]);
    const personas = (await personasRes.json()).data || [];
    const emotions = (await emotionsRes.json()).data || [];

    const personaSelect = $('#synth-persona');
    const personaCurrent = personaSelect.value;
    personaSelect.innerHTML =
      '<option value="">跟随服务端</option>' +
      personas
        .map((item) => `<option value="${esc(item.key)}">${esc(item.key)} · ${esc(item.label)}</option>`)
        .join('');
    if (personaCurrent) personaSelect.value = personaCurrent;

    emotions.forEach((item) => emotionStyles.set(item.id, item));
    const emotionSelect = $('#synth-emotion');
    const emotionCurrent = emotionSelect.value;
    emotionSelect.innerHTML =
      '<option value="">自动检测</option>' +
      emotions
        .map((item) => `<option value="${esc(item.id)}">${esc(item.id)} · ${esc(item.label)}</option>`)
        .join('');
    if (emotionCurrent) emotionSelect.value = emotionCurrent;
    syncEmotionEditor();
  } catch (_) {
    /* 读取失败时保留 HTML 里的静态选项 */
  }
}

const EMOTION_STORE_KEY = 'voiceforge.emotionParams.v2';
const emotionOverrides = (() => {
  try {
    return JSON.parse(localStorage.getItem(EMOTION_STORE_KEY) || '{}') || {};
  } catch (_) {
    return {};
  }
})();

function emotionBase(id) {
  const item = emotionStyles.get(id || 'neutral') || {};
  return {
    speed: Number(item.speed ?? 1),
    gain: Number(item.gain ?? 1),
    pause: Number(item.pause ?? 1),
    pitch: Number(item.pitch ?? 0),
  };
}

function emotionValues(id) {
  return { ...emotionBase(id), ...(emotionOverrides[id] || {}) };
}

function customEmotionParams(id) {
  const custom = emotionOverrides[id];
  if (!custom) return null;
  const base = emotionBase(id);
  const changed = ['speed', 'gain', 'pause', 'pitch'].some(
    (key) => Number(custom[key]) !== undefined && Math.abs(Number(custom[key]) - base[key]) > 1e-6
  );
  return changed ? { ...base, ...custom } : null;
}

function readEmotionSliders() {
  return {
    speed: Number(Number($('#e-speed').value).toFixed(2)),
    gain: Number(Number($('#e-gain').value).toFixed(2)),
    pause: Number(Number($('#e-pause').value).toFixed(2)),
    pitch: Number(Number($('#e-pitch').value).toFixed(2)),
  };
}

function saveEmotionOverrides() {
  try {
    localStorage.setItem(EMOTION_STORE_KEY, JSON.stringify(emotionOverrides));
  } catch (_) {
    /* 隐私模式下 localStorage 可能不可用 */
  }
}

let syncingEmotion = false;

function setEditorSliders(values) {
  syncingEmotion = true;
  try {
    $('#e-speed').value = values.speed;
    $('#e-gain').value = values.gain;
    $('#e-pause').value = values.pause;
    $('#e-pitch').value = values.pitch;
    ['#e-speed', '#e-gain', '#e-pause', '#e-pitch'].forEach((selector) => {
      $(selector).dispatchEvent(new Event('input'));
    });
  } finally {
    syncingEmotion = false;
  }
}

function syncEmotionEditor() {
  const id = $('#synth-emotion').value;
  const enabled = Boolean(id);
  $$('#emotion-editor input[type="range"]').forEach((input) => { input.disabled = !enabled; });
  $('#emotion-reset').disabled = !enabled;
  $('#emotion-preview').disabled = !enabled;
  $('#emotion-editor-hint').textContent = enabled
    ? `当前 ${id}：微调后合成会随请求发送`
    : '自动检测时按文本判断；选择一种情绪后可微调';
  if (enabled) {
    setEditorSliders(emotionValues(id));
  } else {
    setEditorSliders({ speed: 1, gain: 1, pause: 1, pitch: 0 });
  }
  renderEmotionMeta();
}

function renderEmotionMeta() {
  const id = $('#synth-emotion').value;
  const box = $('#emotion-meta');
  if (!id) {
    box.innerHTML = '<span class="chip muted">自动检测：按文本语气选择情绪</span>';
    return;
  }
  const base = emotionBase(id);
  const values = emotionValues(id);
  const changed = ['speed', 'gain', 'pause', 'pitch'].some((key) => Math.abs(values[key] - base[key]) > 1e-6);
  const sign = values.pitch > 0 ? '+' : '';
  box.innerHTML =
    `<span class="chip muted">情绪参数：语速 ×${values.speed.toFixed(2)} · 音量 ×${values.gain.toFixed(2)} · ` +
    `停顿 ×${values.pause.toFixed(2)} · 音高 ${sign}${values.pitch.toFixed(2)}</span>` +
    (changed ? '<span class="chip">已微调</span>' : '');
}

function onEmotionSlider() {
  if (syncingEmotion) return;
  const id = $('#synth-emotion').value;
  if (!id) return;
  emotionOverrides[id] = readEmotionSliders();
  saveEmotionOverrides();
  renderEmotionMeta();
}

function resetEmotionParams() {
  const id = $('#synth-emotion').value;
  if (!id) return;
  delete emotionOverrides[id];
  saveEmotionOverrides();
  syncEmotionEditor();
  toast(`已恢复 ${id} 的默认情绪参数`);
}

async function previewEmotion() {
  const id = $('#synth-emotion').value;
  if (!id) return toast('先选一种情绪');
  const button = $('#emotion-preview');
  const body = {
    input: $('#synth-text').value.trim() || '今天也要一起加油呀。',
    emotion: id,
    emotion_strength: Number($('#synth-emotion-strength').value),
    response_format: 'wav',
  };
  const custom = customEmotionParams(id);
  if (custom) body.emotion_params = { [id]: custom };
  const voice = $('#synth-voice').value;
  const persona = $('#synth-persona').value;
  const changer = $('#synth-changer').value;
  if (voice) body.voice = voice;
  if (persona) body.persona = persona;
  if (changer) body.voice_changer = changer;

  setBusy(button, true, '试听中…');
  $('#emotion-preview-meta').innerHTML = '';
  try {
    const response = await api('/v1/audio/speech', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    const blob = await response.blob();
    attachAudio($('#emotion-preview-audio'), blob, null, '');
    const meta = [
      ['后端', headerText(response.headers, 'X-Voiceforge-Backend')],
      ['情绪', headerText(response.headers, 'X-Voiceforge-Emotion')],
      ['说明', headerText(response.headers, 'X-Voiceforge-Note')],
    ].filter(([, value]) => value);
    $('#emotion-preview-meta').innerHTML = meta
      .map(([label, value]) => `<span class="chip muted">${esc(label)}：${esc(value)}</span>`)
      .join('');
  } catch (error) {
    toast(error.message);
  } finally {
    setBusy(button, false);
  }
}

/* ---------- 合成调试 ---------- */

function bindOutput(input, output, digits = 2) {
  const target = $(output);
  const sync = () => { target.textContent = Number(input.value).toFixed(digits); };
  input.addEventListener('input', sync);
  sync();
}

async function synthesize() {
  const button = $('#synth-go');
  const text = $('#synth-text').value.trim();
  if (!text) return toast('先写一点要朗读的文本');

  const body = {
    input: text,
    response_format: $('#synth-format').value,
    speed: Number($('#synth-speed').value),
    emotion_strength: Number($('#synth-emotion-strength').value),
    oral: Number($('#synth-oral').value),
  };
  const voice = $('#synth-voice').value;
  const persona = $('#synth-persona').value;
  const emotion = $('#synth-emotion').value;
  const changer = $('#synth-changer').value;
  const pitch = Number($('#synth-pitch').value);
  const volume = Number($('#synth-volume').value);
  if (voice) body.voice = voice;
  if (persona) body.persona = persona;
  if (emotion) {
    body.emotion = emotion;
    const custom = customEmotionParams(emotion);
    if (custom) body.emotion_params = { [emotion]: custom };
  }
  if (changer) body.voice_changer = changer;
  if (pitch) body.pitch_shift = pitch;
  if (Math.abs(volume - 1) > 0.001) body.volume = volume;

  setBusy(button, true, '合成中…');
  $('#synth-meta').innerHTML = '';
  try {
    const response = await api('/v1/audio/speech', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    const blob = await response.blob();
    attachAudio($('#synth-audio'), blob, $('#synth-download'), `voiceforge.${$('#synth-format').value}`);
    const meta = [
      ['后端', headerText(response.headers, 'X-Voiceforge-Backend')],
      ['音色', headerText(response.headers, 'X-Voiceforge-Voice')],
      ['情绪', headerText(response.headers, 'X-Voiceforge-Emotion')],
      ['分句', headerText(response.headers, 'X-Voiceforge-Segments')],
      ['词级时间戳', headerText(response.headers, 'X-Voiceforge-Words')],
      ['说明', headerText(response.headers, 'X-Voiceforge-Note')],
    ].filter(([, value]) => value);
    $('#synth-meta').innerHTML = meta
      .map(([label, value]) => `<span class="chip muted">${esc(label)}：${esc(value)}</span>`)
      .join('');
  } catch (error) {
    toast(error.message);
  } finally {
    setBusy(button, false);
  }
}

/* ---------- 音色克隆 ---------- */

function humanSize(bytes) {
  if (bytes >= 1024 * 1024) return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
  return `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

async function drawWave(file) {
  const wave = $('#clone-wave');
  wave.hidden = false;
  wave.innerHTML = Array.from({ length: 24 }, () => '<span style="height:4px"></span>').join('');
  const Context = window.AudioContext || window.webkitAudioContext;
  if (!Context) return;
  const context = new Context();
  try {
    const buffer = await context.decodeAudioData(await file.arrayBuffer());
    const samples = buffer.getChannelData(0);
    const bars = 56;
    const step = Math.max(1, Math.floor(samples.length / bars));
    const peaks = [];
    for (let index = 0; index < bars; index += 1) {
      let peak = 0;
      const start = index * step;
      for (let cursor = 0; cursor < step; cursor += 8) {
        peak = Math.max(peak, Math.abs(samples[start + cursor] || 0));
      }
      peaks.push(peak);
    }
    const max = Math.max(...peaks, 0.001);
    wave.innerHTML = peaks
      .map((peak) => `<span style="height:${Math.max(2, Math.round((peak / max) * 38))}px"></span>`)
      .join('');
    $('#clone-file-info').textContent =
      `${file.name} · ${buffer.duration.toFixed(1)} 秒 · ${humanSize(file.size)}`;
  } catch (_) {
    wave.hidden = true;
  } finally {
    context.close().catch(() => {});
  }
}

async function matchCloneVoice(filename) {
  const box = $('#clone-match');
  state.cloneMatch = '';
  state.cloneMatchRvc = false;
  if (!filename) {
    box.hidden = true;
    return;
  }
  try {
    const data = await (await api(`/v1/voices/match?q=${encodeURIComponent(filename)}`)).json();
    const best = (data.data || [])[0];
    box.hidden = false;
    if (!best) {
      box.className = 'result';
      box.textContent = '未匹配到已有 RVC 权重，将直接用参考音频克隆；音色转换也可走参考音色模式。';
      return;
    }
    state.cloneMatch = best.id;
    state.cloneMatchRvc = Boolean(best.has_rvc);
    if (best.has_rvc) {
      box.className = 'result ok';
      box.textContent = `已自动匹配 RVC 权重：${best.name}。建档时会复用该权重，音色转换可直接使用。`;
      const select = $('#convert-voice');
      if (Array.from(select.options).some((option) => option.value === best.id)) {
        select.value = best.id;
        updateConvertMode();
      }
    } else {
      box.className = 'result';
      box.textContent = `已匹配参考音色：${best.name}（没有 RVC 权重），将直接用参考音频克隆。`;
    }
  } catch (_) {
    box.hidden = true;
  }
}

async function cloneFileChanged() {
  const file = $('#clone-audio').files[0];
  const audio = $('#clone-preview');
  const wave = $('#clone-wave');
  if (!file) {
    $('#clone-file-info').textContent = '3–10 秒干净人声 · wav / mp3 / m4a';
    audio.hidden = true;
    wave.hidden = true;
    wave.innerHTML = '';
    $('#clone-match').hidden = true;
    state.cloneMatch = '';
    state.cloneMatchRvc = false;
    return;
  }
  $('#clone-file-info').textContent = `${file.name} · ${humanSize(file.size)}`;
  if (!$('#clone-name').value.trim()) {
    $('#clone-name').value = file.name.replace(/\.[^.]+$/, '').slice(0, 40);
  }
  if (audio.dataset.url) URL.revokeObjectURL(audio.dataset.url);
  const url = URL.createObjectURL(file);
  audio.dataset.url = url;
  audio.src = url;
  audio.hidden = false;
  await drawWave(file);
  await matchCloneVoice(file.name);
}

function renderCloneCard(profile) {
  const card = $('#clone-card');
  card.hidden = false;
  card.innerHTML = `
    <div class="clone-avatar">${esc((profile.name || '音').slice(0, 1))}</div>
    <div>
      <div class="name">${esc(profile.name)}</div>
      <div class="sub">${esc(profile.character || '未填写描述')} · kind=${esc(profile.kind || 'profile')} · ${profile.ready ? '可用' : '未就绪'}</div>
      <div class="sub">参考音频 ${profile.files?.ref_audio ? '✓' : '—'} · RVC 权重 ${profile.files?.model_pth ? '✓' : '—'} · ${esc(profile.id)}</div>
    </div>
    <div class="voice-actions">
      <button type="button" class="ghost small" data-clone-use="${esc(profile.id)}">用这个音色合成</button>
    </div>`;
}

async function previewVoice(id) {
  try {
    const text = $('#synth-text').value.trim() || '你好，很高兴认识你。';
    const response = await api(`/v1/voices/${encodeURIComponent(id)}/preview?text=${encodeURIComponent(text)}`);
    attachAudio($('#synth-audio'), await response.blob(), $('#synth-download'), 'preview.wav');
    toast('正在试听音色');
  } catch (error) {
    toast(error.message);
  }
}

async function deleteVoice(id) {
  if (!window.confirm('确定删除这个音色档案？模型与参考音频会一起删除。')) return;
  try {
    await api(`/v1/voices/${encodeURIComponent(id)}`, { method: 'DELETE' });
    await loadVoices();
    toast('音色已删除');
  } catch (error) {
    toast(error.message);
  }
}

function useVoice(id) {
  if (!Array.from($('#synth-voice').options).some((option) => option.value === id)) return;
  $('#synth-voice').value = id;
  switchTab('synth');
  toast('已选择该音色，可以直接合成');
}

async function cloneSubmit(event) {
  event.preventDefault();
  const button = $('#clone-form button[type="submit"]');
  const file = $('#clone-audio').files[0];
  if (!file) return toast('请选择参考音频');
  const name = $('#clone-name').value.trim() || file.name.replace(/\.[^.]+$/, '').slice(0, 40);
  if (!$('#clone-consent').checked) return toast('请先确认拥有该声音的使用权');
  const useRvc = $('#clone-rvc').checked;
  const model = $('#clone-pth').files[0];
  if (useRvc && !model) return toast('勾选了手动 RVC，请选择 .pth 模型');

  const form = new FormData();
  form.append('name', name);
  form.append('character', $('#clone-character').value.trim());
  form.append('ref_text', $('#clone-ref-text').value.trim());
  form.append('consent', 'true');
  form.append('reference', file, file.name);
  if (model) {
    form.append('model', model, model.name);
    form.append('kind', 'rvc');
  } else {
    form.append('kind', 'reference');
    if (state.cloneMatchRvc && state.cloneMatch) form.append('reuse', state.cloneMatch);
  }
  const index = $('#clone-index').files[0];
  if (index) form.append('index', index, index.name);

  const box = $('#clone-result');
  box.className = 'result';
  box.textContent = '正在建立音色档案…';
  setBusy(button, true, '建立中…');
  try {
    const profile = await (await api('/v1/voices/import/upload', { method: 'POST', body: form })).json();
    box.className = 'result ok';
    const reused = !model && state.cloneMatchRvc ? '，已自动复用匹配到的 RVC 权重' : '';
    box.textContent = `已建立音色：${profile.name}（${profile.id}），kind=${profile.kind}${reused}`;
    renderCloneCard(profile);
    await loadVoices();
    $('#synth-voice').value = profile.id;
    if (profile.kind === 'rvc' || profile.files?.model_pth) $('#convert-voice').value = profile.id;
    updateConvertMode();
  } catch (error) {
    box.className = 'result err';
    box.textContent = error.message;
  } finally {
    setBusy(button, false);
  }
}

async function searchVoices() {
  const query = $('#search-q').value.trim();
  if (!query) return toast('输入角色名再检索');
  state.searchQuery = query;
  const list = $('#search-list');
  const box = $('#search-result');
  list.innerHTML = '<li class="sub">检索中…</li>';
  box.textContent = '';
  try {
    const data = await (await api(`/v1/voices/search?q=${encodeURIComponent(query)}`)).json();
    const candidates = data.candidates || [];
    if (!candidates.length) {
      list.innerHTML = '<li class="sub">没有找到候选，可以换关键词或用参考音频克隆。</li>';
      return;
    }
    list.innerHTML = candidates
      .slice(0, 12)
      .map(
        (item, index) => `
        <li>
          <div class="row">
            <div>
              <div class="name">${esc(item.title)}</div>
              <div class="sub">${esc(item.provider)} · 匹配度 ${esc(item.score)} · ${esc(item.detail || '')}</div>
            </div>
            <button class="ghost" type="button" data-candidate="${index}">建档</button>
          </div>
        </li>`
      )
      .join('');
  } catch (error) {
    list.innerHTML = '';
    box.className = 'result err';
    box.textContent = error.message;
  }
}

async function cloneCandidate(index, button) {
  if (!state.searchQuery) return;
  if (!confirm(`确认拥有「${state.searchQuery}」相关声音的使用权，并从候选 ${index + 1} 建档？`)) return;
  const box = $('#search-result');
  setBusy(button, true, '建档中…');
  try {
    const data = await (
      await api('/v1/voices/clone', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ query: state.searchQuery, candidate: index, accept_rights: true }),
      })
    ).json();
    box.className = 'result ok';
    box.textContent = `已建档：${data.profile.name}（${data.profile.id}）`;
    await loadVoices();
  } catch (error) {
    box.className = 'result err';
    box.textContent = error.message;
  } finally {
    setBusy(button, false);
  }
}

/* ---------- 音色转换 ---------- */

async function convertSubmit(event) {
  event.preventDefault();
  const button = $('#convert-form button[type="submit"]');
  const file = $('#convert-file').files[0];
  if (!file) return toast('请选择源音频');
  const voice = $('#convert-voice').value;
  if (!voice) return toast('请选择目标音色');

  const option = $('#convert-voice').options[$('#convert-voice').selectedIndex];
  const referenceMode = option?.dataset.mode === '参考音频';
  const form = new FormData();
  form.append('file', file, file.name);
  form.append('voice', voice);
  form.append('pitch', $('#convert-pitch').value || '0');
  form.append('indexRate', $('#convert-index-rate').value || '0.75');
  form.append('protect', $('#convert-protect').value || '0.33');

  const box = $('#convert-result');
  box.className = 'result';
  box.textContent = referenceMode
    ? '该音色没有 RVC 权重，正在识别文字并用参考音色重新合成…'
    : '转换中，首次加载 RVC 模型会慢一些…';
  setBusy(button, true, '转换中…');
  try {
    const response = await api('/convert', { method: 'POST', body: form });
    const blob = await response.blob();
    attachAudio($('#convert-audio'), blob, $('#convert-download'), 'converted.wav');
    const mode = headerText(response.headers, 'X-Voiceforge-Convert-Mode');
    const transcript = headerText(response.headers, 'X-Voiceforge-Transcript');
    box.className = 'result ok';
    box.textContent = mode === 'reference'
      ? `参考音色转换完成：${(blob.size / 1024).toFixed(1)} KB${transcript ? ` · 识别为「${transcript}」` : ''}`
      : `转换完成：${(blob.size / 1024).toFixed(1)} KB，后端 ${headerText(response.headers, 'X-Voiceforge-Backend') || 'rvc'}`;
  } catch (error) {
    box.className = 'result err';
    box.textContent = referenceMode
      ? `${error.message}（参考音色模式需要 ASR 在线）`
      : `${error.message}（RVC 未启动时：voiceforge services start --name rvc）`;
  } finally {
    setBusy(button, false);
  }
}

/* ---------- 语音识别 ---------- */

async function loadAsrStatus() {
  const line = $('#asr-status');
  if (!line) return;
  try {
    const data = await (await api('/v1/asr')).json();
    const info = data.data || {};
    if (info.reachable) {
      line.textContent = `ASR 在线：${info.url}（${info.model}），桌宠可以直接「听」`;
    } else {
      const tip = (data.guide || [])[1] || `启用命令：${data.enable_command || 'py -3.14 -m voiceforge asr enable --yes'}`;
      line.textContent = `ASR 未就绪。${tip}${data.log ? `；日志 ${data.log}` : ''}`;
    }
  } catch (error) {
    line.textContent = `ASR 状态读取失败：${error.message}`;
  }
}

async function asrSubmit(event) {
  event.preventDefault();
  const button = $('#asr-form button[type="submit"]');
  const file = $('#asr-file').files[0];
  if (!file) return toast('请选择音频文件');

  const form = new FormData();
  form.append('file', file, file.name);
  const language = $('#asr-language').value;
  if (language) form.append('language', language);

  const box = $('#asr-result');
  box.className = 'result';
  box.textContent = '识别中…';
  setBusy(button, true, '识别中…');
  try {
    const data = await (await api('/v1/audio/transcriptions', { method: 'POST', body: form })).json();
    const text = data.text || '';
    $('#asr-text').value = text || '（识别结果为空）';
    box.className = 'result ok';
    box.textContent = `识别完成${data.language ? ` · 语言 ${data.language}` : ''}${data.duration ? ` · ${data.duration}s` : ''}`;
    $('#asr-audio').src = URL.createObjectURL(file);
    $('#asr-audio').hidden = false;
  } catch (error) {
    box.className = 'result err';
    box.textContent = error.message;
    $('#asr-text').value = '';
  } finally {
    setBusy(button, false);
  }
}

/* ---------- 接入 AI 宠物 ---------- */

function playBase64Audio(b64, format = 'wav') {
  try {
    const bytes = atob(b64);
    const buffer = new Uint8Array(bytes.length);
    for (let i = 0; i < bytes.length; i += 1) buffer[i] = bytes.charCodeAt(i);
    const url = URL.createObjectURL(new Blob([buffer], { type: `audio/${format}` }));
    const player = new Audio(url);
    player.addEventListener('ended', () => URL.revokeObjectURL(url), { once: true });
    player.play().catch(() => URL.revokeObjectURL(url));
  } catch (_) {
    toast('浏览器播放失败，请检查音频设备');
  }
}

function copyButton(text, label = '复制配置') {
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'ghost';
  button.textContent = label;
  button.addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(text);
      button.textContent = '已复制';
      setTimeout(() => { button.textContent = label; }, 1500);
    } catch (_) {
      toast('复制失败，请手动选中文本');
    }
  });
  return button;
}

function renderAdapters(payload) {
  const list = $('#pet-list');
  list.innerHTML = '';
  (payload.data || []).forEach((adapter) => {
    const card = document.createElement('article');
    card.className = 'pet-card';

    const header = document.createElement('header');
    const title = document.createElement('h3');
    title.textContent = adapter.name;
    header.appendChild(title);
    header.appendChild(copyButton(JSON.stringify(adapter.config, null, 2)));
    card.appendChild(header);

    const tags = document.createElement('div');
    tags.className = 'tags';
    (adapter.targets || []).forEach((target) => {
      const span = document.createElement('span');
      span.textContent = target;
      tags.appendChild(span);
    });
    card.appendChild(tags);

    const summary = document.createElement('p');
    summary.className = 'hint';
    summary.textContent = adapter.summary || '';
    card.appendChild(summary);

    // 插件包：Trae 装技能目录，其余桌宠落到 ~/.voiceforge/adapters，都自带可直接运行的 speak.py
    if (adapter.plugin) {
      const pluginRow = document.createElement('div');
      pluginRow.className = 'row-actions';
      const install = document.createElement('button');
      install.type = 'button';
      install.className = 'ghost';
      install.textContent = adapter.plugin.label || '安装宠物语音插件';
      install.addEventListener('click', async () => {
        setBusy(install, true, '正在安装…');
        try {
          const data = await (await api(adapter.plugin.install_url, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ target: adapter.plugin.target || adapter.id }),
          })).json();
          const where = data.path || data.dir || '';
          toast(`已安装到 ${where}${data.hint ? `；${data.hint}` : ''}`);
        } catch (error) {
          toast(error.message);
        } finally {
          setBusy(install, false);
        }
      });
      const download = document.createElement('a');
      download.className = 'link ghost';
      download.href = adapter.plugin.download_url;
      download.setAttribute('download', `voiceforge-pet-${adapter.plugin.target || adapter.id}.zip`);
      download.textContent = '下载插件包';
      pluginRow.append(install, download);
      card.appendChild(pluginRow);
    }

    // 这个开关只控制服务端事件播放，不会给桌宠本身安装语音能力
    const speech = adapter.speech || { enabled: false };
    const speechRow = document.createElement('div');
    speechRow.className = 'row-actions';
    const toggle = document.createElement('button');
    toggle.type = 'button';
    if (!adapter.speech || !adapter.speech.toggle_url) {
      // 旧版服务没有这个接口，直接禁用并说明，避免点出 404/501
      toggle.disabled = true;
      toggle.textContent = '当前服务版本不含语音输出接口';
    } else {
      const renderSpeech = (enabled) => {
        toggle.className = enabled ? 'ghost active' : 'ghost';
        toggle.textContent = enabled ? '服务端默认播放已开启（点击关闭）' : '开启服务端默认播放';
      };
      renderSpeech(Boolean(speech.enabled));
      toggle.addEventListener('click', async () => {
        setBusy(toggle, true, '正在试播…');
        try {
          const data = await (await api(speech.toggle_url, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              adapter: adapter.id,
              enabled: !speech.enabled,
              text: speech.preview_text,
            }),
          })).json();
          speech.enabled = data.enabled;
          renderSpeech(data.enabled);
          if (!data.enabled) {
            toast(`已关闭 ${adapter.name} 的服务端默认播放`);
          } else if (data.played) {
            toast(`已开启 ${adapter.name} 的服务端默认播放，示例语音已播放`);
          } else if (data.audio_base64) {
            // 服务端放不出声（远端/无音频设备）时，退回浏览器播放，插件仍需保证用户听到
            playBase64Audio(data.audio_base64, data.format || 'wav');
            toast(`已开启 ${adapter.name} 的服务端默认播放，本机播放失败，已改用浏览器播放`);
          } else {
            toast(`已开启 ${adapter.name} 的服务端默认播放，但本机播放失败：检查音频设备，或把音频取回客户端播放`);
          }
        } catch (error) {
          // 失败时回到当前真实状态，别停留在「正在试播…」
          renderSpeech(Boolean(speech.enabled));
          toast(error.message);
        } finally {
          toggle.disabled = false;
        }
      });
    }
    speechRow.appendChild(toggle);
    card.appendChild(speechRow);

    const config = document.createElement('pre');
    config.className = 'code';
    config.textContent = JSON.stringify(adapter.config, null, 2);
    card.appendChild(config);

    (adapter.modes || []).forEach((mode) => {
      const box = document.createElement('div');
      box.className = 'mode';
      const heading = document.createElement('h4');
      heading.textContent = mode.name;
      box.appendChild(heading);
      const pre = document.createElement('pre');
      pre.className = 'code';
      pre.textContent = mode.example || JSON.stringify(mode.config, null, 2);
      box.appendChild(pre);
      const actions = document.createElement('div');
      actions.className = 'row-actions';
      actions.appendChild(copyButton(mode.example || JSON.stringify(mode.config, null, 2), '复制'));
      box.appendChild(actions);
      card.appendChild(box);
    });

    const endpoints = adapter.endpoints || {};
    const keys = Object.keys(endpoints);
    if (keys.length) {
      const details = document.createElement('details');
      const summaryEl = document.createElement('summary');
      summaryEl.textContent = '接口一览';
      details.appendChild(summaryEl);
      const pre = document.createElement('pre');
      pre.className = 'code';
      pre.textContent = keys
        .map((key) => `${key.padEnd(12)} ${endpoints[key].method} ${endpoints[key].url}`)
        .join('\n');
      details.appendChild(pre);
      card.appendChild(details);
    }

    list.appendChild(card);
  });
}

async function loadAdapters() {
  const list = $('#pet-list');
  list.innerHTML = '<p class="hint">正在读取接入方式…</p>';
  try {
    const data = await (await api('/v1/pet/adapters')).json();
    renderAdapters(data);
  } catch (error) {
    list.innerHTML = `<p class="result err">${esc(error.message)}</p>`;
  }
}

/* ---------- 初始化 ---------- */

function switchTab(name) {
  $$('.tab').forEach((tab) => tab.classList.toggle('active', tab.dataset.tab === name));
  $$('.panel').forEach((panel) => panel.classList.toggle('active', panel.id === `tab-${name}`));
  if (name === 'pet' && !$('#pet-list').dataset.loaded) {
    $('#pet-list').dataset.loaded = '1';
    loadAdapters();
  }
  if (name === 'asr') loadAsrStatus();
}

function init() {
  const tokenInput = $('#token');
  tokenInput.value = state.token;
  tokenInput.addEventListener('change', () => {
    state.token = tokenInput.value.trim();
    localStorage.setItem('voiceforge.token', state.token);
    loadHealth();
    loadVoices();
    $('#pet-list').dataset.loaded = '';
  });

  $$('.tab').forEach((tab) => tab.addEventListener('click', () => switchTab(tab.dataset.tab)));
  $('#refresh').addEventListener('click', () => { loadHealth(); loadVoices(); });
  $('#voices-reload').addEventListener('click', loadVoices);
  const asrCheck = $('#asr-check');
  if (asrCheck) asrCheck.addEventListener('click', loadAsrStatus);

  $('#base-url').textContent = `${location.origin}/v1`;

  bindOutput($('#synth-speed'), '#out-speed', 2);
  bindOutput($('#synth-pitch'), '#out-pitch', 0);
  bindOutput($('#synth-volume'), '#out-volume', 2);
  bindOutput($('#synth-emotion-strength'), '#out-emotion', 2);
  bindOutput($('#synth-oral'), '#out-oral', 2);
  bindOutput($('#e-speed'), '#out-e-speed', 2);
  bindOutput($('#e-gain'), '#out-e-gain', 2);
  bindOutput($('#e-pause'), '#out-e-pause', 2);
  bindOutput($('#e-pitch'), '#out-e-pitch', 2);

  $('#synth-go').addEventListener('click', synthesize);
  $('#synth-emotion').addEventListener('change', syncEmotionEditor);
  ['#e-speed', '#e-gain', '#e-pause', '#e-pitch'].forEach((selector) => {
    $(selector).addEventListener('input', onEmotionSlider);
  });
  $('#emotion-reset').addEventListener('click', resetEmotionParams);
  $('#emotion-preview').addEventListener('click', previewEmotion);
  $('#clone-form').addEventListener('submit', cloneSubmit);
  $('#clone-audio').addEventListener('change', cloneFileChanged);
  $('#clone-presets').addEventListener('click', (event) => {
    const button = event.target.closest('button[data-character]');
    if (!button) return;
    $('#clone-character').value = button.dataset.character;
  });
  $('#clone-rvc').addEventListener('change', () => {
    $('#clone-rvc-fields').hidden = !$('#clone-rvc').checked;
  });
  $('#convert-voice').addEventListener('change', updateConvertMode);
  const drop = $('#clone-drop');
  ['dragenter', 'dragover'].forEach((name) => {
    drop.addEventListener(name, (event) => {
      event.preventDefault();
      drop.classList.add('dragover');
    });
  });
  ['dragleave', 'drop'].forEach((name) => {
    drop.addEventListener(name, (event) => {
      event.preventDefault();
      drop.classList.remove('dragover');
    });
  });
  drop.addEventListener('drop', (event) => {
    const file = event.dataTransfer?.files?.[0];
    if (!file) return;
    const transfer = new DataTransfer();
    transfer.items.add(file);
    $('#clone-audio').files = transfer.files;
    cloneFileChanged();
  });
  $('#voice-list').addEventListener('click', (event) => {
    const button = event.target.closest('button[data-voice-action]');
    if (!button) return;
    const id = button.dataset.voiceId;
    if (button.dataset.voiceAction === 'preview') previewVoice(id);
    else if (button.dataset.voiceAction === 'delete') deleteVoice(id);
    else useVoice(id);
  });
  $('#clone-card').addEventListener('click', (event) => {
    const button = event.target.closest('button[data-clone-use]');
    if (button) useVoice(button.dataset.cloneUse);
  });
  $('#search-go').addEventListener('click', searchVoices);
  $('#search-q').addEventListener('keydown', (event) => { if (event.key === 'Enter') searchVoices(); });
  $('#search-list').addEventListener('click', (event) => {
    const button = event.target.closest('button[data-candidate]');
    if (button) cloneCandidate(Number(button.dataset.candidate), button);
  });
  $('#convert-form').addEventListener('submit', convertSubmit);
  $('#asr-form').addEventListener('submit', asrSubmit);
  $('#asr-copy').addEventListener('click', async () => {
    const text = $('#asr-text').value.trim();
    if (!text) return toast('还没有识别结果');
    try { await navigator.clipboard.writeText(text); toast('已复制'); } catch (_) { toast('复制失败'); }
  });
  $('#asr-to-synth').addEventListener('click', () => {
    const text = $('#asr-text').value.trim();
    if (!text) return toast('还没有识别结果');
    $('#synth-text').value = text;
    switchTab('synth');
    toast('已送到合成调试');
  });
  $('#pet-reload').addEventListener('click', loadAdapters);

  api('/v1/voice-changers')
    .then((response) => response.json())
    .then((data) => {
      $('#synth-changer').innerHTML =
        '<option value="">跟随服务端</option>' +
        (data.data || [])
          .map((item) => `<option value="${esc(item.id)}">${esc(item.id)} · ${esc(item.label)}</option>`)
          .join('');
      if (data.current) $('#synth-changer').value = data.current;
    })
    .catch(() => {});

  loadHealth();
  loadVoices();
  loadSpeechOptions();
}

init();
