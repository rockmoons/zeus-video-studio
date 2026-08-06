# Zeus Web Frontend

这是 MoneyPrinterTurbo 的正式 React 前端，视觉基准来自已确认的 `frontend-demo`。

## 当前已接入

- Bearer Token 登录、会话恢复与退出；
- 当前用户身份与管理员角色显示；
- 分页任务列表；
- 视频任务提交；
- Vite 开发环境代理到 FastAPI `127.0.0.1:8080`。

## 开发运行

先在项目根目录启动 FastAPI：

```powershell
.\.venv\Scripts\python.exe main.py
```

再启动前端：

```powershell
cd frontend
npm install
npm run dev -- --port 4174
```

## 构建

```powershell
npm run build
```

`npm run deploy:local` 会清空并重建 `resource/public`。在正式切换默认入口前，不要执行该命令。

## 后续接口适配

- 文案与关键词生成；
- 本地素材、音频和 BGM 上传；
- TTS 音色列表和试听；
- Hifly 数字人、声音资产与克隆；
- 管理员用户与平台设置 REST API；
- 任务轮询、详情、下载、删除和配置恢复。
