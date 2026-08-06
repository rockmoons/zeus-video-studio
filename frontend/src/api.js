const API_BASE = import.meta.env.VITE_API_BASE || "/api/v1";

export function getToken() { return localStorage.getItem("zeus_token") || ""; }
export function setToken(token) { token ? localStorage.setItem("zeus_token", token) : localStorage.removeItem("zeus_token"); }

async function request(path, options = {}) {
  const headers = new Headers(options.headers || {});
  const token = getToken();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (options.body && !(options.body instanceof FormData)) headers.set("Content-Type", "application/json");
  const response = await fetch(`${API_BASE}${path}`, { ...options, headers });
  const payload = await response.json().catch(() => null);
  if (!response.ok || !payload || payload.status >= 400) {
    // token 失效：清空本地令牌并广播事件，App 监听后回到登录页
    if (response.status === 401 && getToken()) {
      setToken("");
      window.dispatchEvent(new CustomEvent("zeus:unauthorized"));
    }
    let message = payload?.data?.error || payload?.message || `请求失败 (${response.status})`;
    // FastAPI 422 校验错误体是 {detail:[{loc,msg,type}]}，取首条信息
    if (Array.isArray(payload?.detail) && payload.detail.length) {
      const first = payload.detail[0];
      const field = Array.isArray(first?.loc) ? first.loc.slice(-1)[0] : "";
      message = field ? `参数错误（${field}）：${first.msg}` : `参数错误：${first.msg}`;
    } else if (typeof payload?.detail === "string") {
      message = payload.detail;
    }
    const error = new Error(message);
    error.status = response.status;
    throw error;
  }
  return payload.data;
}

async function upload(path, file, fields = {}) {
  const body = new FormData(); body.append("file", file);
  Object.entries(fields).forEach(([key,value])=>body.append(key,String(value)));
  return request(path,{method:"POST",body});
}

export const api = {
  login: (username, password) => request("/auth/login", { method: "POST", body: JSON.stringify({ username, password }) }),
  register: (username, password) => request("/auth/register", { method: "POST", body: JSON.stringify({ username, password }) }),
  changePassword: (oldPassword, newPassword) => request("/auth/change-password", { method: "POST", body: JSON.stringify({ old_password: oldPassword, new_password: newPassword }) }),
  me: () => request("/auth/me"),
  logout: () => request("/auth/logout", { method: "POST" }),
  tasks: (page = 1, pageSize = 50) => request(`/tasks?page=${page}&page_size=${pageSize}`),
  task: (id) => request(`/tasks/${encodeURIComponent(id)}`),
  deleteTask: (id) => request(`/tasks/${encodeURIComponent(id)}`, { method: "DELETE" }),
  createVideo: (body) => request("/videos", { method: "POST", body: JSON.stringify(body) }),
  createAudio: (body) => request("/audio", { method: "POST", body: JSON.stringify(body) }),
  voices: () => request("/voices"),
  generateScript: (body) => request("/scripts", { method: "POST", body: JSON.stringify(body) }),
  scriptPrompts: () => request("/script-prompts"),
  generateTerms: (body) => request("/terms", { method: "POST", body: JSON.stringify(body) }),
  douyinExtract: (body) => request("/douyin/extract", { method: "POST", body: JSON.stringify(body) }),
  douyinRewrite: (body) => request("/douyin/rewrite", { method: "POST", body: JSON.stringify(body) }),
  douyinTaskStatus: (taskId) => request(`/douyin/tasks/${encodeURIComponent(taskId)}`),
  digitalHumans: () => request("/digital-humans"),
  digitalHumanCredits: () => request("/digital-humans/credit"),
  digitalHumanVoices: () => request("/digital-human-voices"),
  uploadMaterial: (file) => upload("/video_materials",file),
  getMaterials: () => request("/video_materials"),
  getMusics: () => request("/musics"),
  uploadAudio: (file) => upload("/audios",file),
  uploadMusic: (file) => upload("/musics",file),
  cloneVoice: (file,title) => upload("/digital-human-voices",file,{title}),
  cloneDigitalHuman: (file,cloneType,title,model=2) => upload("/digital-human-clones",file,{clone_type:cloneType,title,model}),
  audioTts: (voice,text,title="") => request("/audio-tts",{method:"POST",body:JSON.stringify({voice,text,title})}),
  editVoice: (voice,body) => request(`/digital-human-voices/${encodeURIComponent(voice)}`,{method:"PATCH",body:JSON.stringify(body)}),

  adminUsers: (page=1,pageSize=20,search="") => request(`/admin/users?page=${page}&page_size=${pageSize}${search?`&search=${encodeURIComponent(search)}`:""}`),
  adminCreateUser: (body) => request("/admin/users",{method:"POST",body:JSON.stringify(body)}),
  adminUpdateUser: (id,body) => request(`/admin/users/${id}`,{method:"PATCH",body:JSON.stringify(body)}),
  adminDeleteUser: (id) => request(`/admin/users/${id}`,{method:"DELETE"}),
  adminResetPassword: (id,password) => request(`/admin/users/${id}/reset-password`,{method:"POST",body:JSON.stringify({password})}),
  adminTasks: (page=1,pageSize=50) => request(`/admin/tasks?page=${page}&page_size=${pageSize}`),
  adminStats: () => request("/admin/stats"),
  adminSettings: () => request("/admin/settings"),
  adminUpdateSettings: (body) => request("/admin/settings",{method:"PUT",body:JSON.stringify(body)}),

  getSettings: () => request("/settings/config"),
  updateSettings: (body) => request("/settings/config",{method:"PUT",body:JSON.stringify(body)}),
  testLlm: (body) => request("/settings/llm/test",{method:"POST",body:JSON.stringify(body)}),
  testHifly: () => request("/settings/hifly/test",{method:"POST"}),

  // ---- 短视频平台一键发布 ----
  publishPlatforms: () => request("/publish/platforms"),
  publishTids: () => request("/publish/tids"),
  publishAccounts: (params = {}) => request(`/publish/accounts?${new URLSearchParams(params)}`),
  publishAccountCheck: (body) => request("/publish/accounts/check",{method:"POST",body:JSON.stringify(body)}),
  publishAccountLogin: (body) => request("/publish/accounts/login",{method:"POST",body:JSON.stringify(body)}),
  publishLoginStatus: (loginId) => request(`/publish/accounts/login/${encodeURIComponent(loginId)}/status`),
  publishAccountDelete: (body) => request("/publish/accounts/delete",{method:"POST",body:JSON.stringify(body)}),
  publishCreate: (body) => request("/publish/records",{method:"POST",body:JSON.stringify(body)}),
  publishRecords: (params = {}) => request(`/publish/records?${new URLSearchParams(params)}`),
  publishRecord: (id) => request(`/publish/records/${id}`),
  publishRetry: (id) => request(`/publish/records/${id}/retry`,{method:"POST"}),
  publishCancel: (id) => request(`/publish/records/${id}/cancel`,{method:"POST"}),
  publishVerifyCode: (id, code) => request(`/publish/records/${id}/verify-code`,{method:"POST",body:JSON.stringify({code})}),
  publishScreenshotUrl: (id) => `${API_BASE}/publish/records/${id}/screenshot`,
  publishSchedules: (params = {}) => request(`/publish/schedules?${new URLSearchParams(params)}`),
  publishScheduleDelete: (id) => request(`/publish/schedules/${encodeURIComponent(id)}`,{method:"DELETE"}),
  generateSocialMetadata: (body) => request("/social-metadata",{method:"POST",body:JSON.stringify(body)}),

  // ---- AI 封面生成 ----
  coverPrompt: (body) => request("/cover/prompt",{method:"POST",body:JSON.stringify(body)}),
  coverGenerate: (body) => request("/cover/generate",{method:"POST",body:JSON.stringify(body)}),
  coverTaskStatus: (id) => request(`/cover/tasks/${encodeURIComponent(id)}`),
  coverUploadReference: (file) => upload("/cover/reference",file),
  coverAssets: (params = {}) => request(`/cover/assets?${new URLSearchParams(params)}`),
  coverAssetDelete: (id) => request(`/cover/assets/${encodeURIComponent(id)}`,{method:"DELETE"}),
};

