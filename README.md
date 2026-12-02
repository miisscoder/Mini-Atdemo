# Mini Atdemo MVP V1.0

基于 React、TypeScript、Vite、FastAPI、SQLAlchemy、psycopg 和 DeepSeek 的单文件 HTML 应用生成器。

## 系统架构

生产环境前后端分离部署：

- **前端托管平台**：React + TypeScript + Vite 构建为静态文件，发布到 EdgeOne Pages 或阿里云 ESA。浏览器使用 HTTPS 请求 FastAPI 公网 API。
- **阿里云服务器**：单独运行 Python FastAPI，执行 Agent 工作流、调用 DeepSeek 并处理业务逻辑。服务器不运行 PostgreSQL。
- **数据库**：Mini Atdemo 独立 Neon PostgreSQL Project，用于项目、对话和代码版本持久化。

Gold Lens 与 Mini Atdemo 必须使用不同的 Neon Project、凭据、连接字符串和数据。不得复用 Gold Lens 的 `DATABASE_URL`。

本地开发可分别启动 Vite 与 FastAPI，也可使用 Compose 的 `local` profile 联调。生产 Compose 默认只运行 FastAPI，不部署 React 前端。

## 数据库设计

SQLAlchemy 模型位于 `backend/app/models.py`：

- `projects`：项目名称、原始需求、分析、计划、当前版本 ID 和创建时间。
- `conversations`：项目关联的用户/助手消息和时间。
- `code_versions`：项目关联的递增版本号、完整 HTML 和时间。

应用启动时 `backend/app/main.py` 使用 SQLAlchemy `Base.metadata.create_all` 创建缺失表。没有 Alembic 迁移配置。此初始化只针对 `DATABASE_URL` 指定的 Mini Atdemo Neon 数据库。Neon 控制台复制该专属 Project 的 PostgreSQL pooled/连接池地址，保留 TLS/SSL 参数，驱动格式为 `postgresql+psycopg://...`。不连接 Gold Lens 数据库。

## 本地开发

需要 Python 3.11+、Node.js 20+，以及 Mini Atdemo 专属 Neon Project。将 `.env.example` 作为格式参考，在 `backend/.env` 设置 `DATABASE_URL`、`DEEPSEEK_API_KEY`，以及可选 `DEEPSEEK_BASE_URL`、`DEEPSEEK_MODEL`、`CORS_ORIGINS`。

启动后端（终端一）：

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn app.main:app --reload
```

启动前端（终端二）：

```powershell
cd frontend
npm install
$env:VITE_API_BASE_URL="http://localhost:8000"
npm run dev
```

打开 `http://localhost:5173`。FastAPI 文档位于 `http://localhost:8000/docs`。Vite 开发代理仍可用于未设置 `VITE_API_BASE_URL` 的本地场景。

也可以使用根目录 Compose 联调。先通过 shell/安全环境注入 `DATABASE_URL` 和 `DEEPSEEK_API_KEY`，再运行：

```powershell
docker compose --profile local up --build
```

该命令启动 FastAPI 和 Vite 开发服务器；PostgreSQL 仍由 Neon 提供，不会启动本地数据库容器。

## 生产部署：前后端分离

### 1. 部署 FastAPI 公网 API

在阿里云服务器部署后端代码和 `backend/Dockerfile`，构建并运行 API 容器：

```sh
docker build -t mini-atdemo-api ./backend
docker run -d --name mini-atdemo-api -p 8000:8000 \
  -e DATABASE_URL="$DATABASE_URL" \
  -e DEEPSEEK_API_KEY="$DEEPSEEK_API_KEY" \
  -e CORS_ORIGINS="https://<your-pages-domain>,https://<your-custom-domain>" \
  mini-atdemo-api
```

`DATABASE_URL`、`DEEPSEEK_API_KEY` 必须由服务器安全环境或 Secret 管理注入，不要写入命令历史、镜像、Compose、源码或 Git。为 API 配置公网 HTTPS 域名（例如 `https://api.example.com`），反向代理终止 TLS 并转发至容器 8000 端口。API 公网地址必须可被前端托管平台通过 HTTPS 访问。

`CORS_ORIGINS` 是逗号分隔的精确前端来源列表，填写 EdgeOne Pages / ESA 分配的 HTTPS 域名及实际使用的自定义域名，不要填 API 域名。后端默认仅允许本地开发源。

### 2. 构建并托管前端

在托管平台连接仓库，将项目根目录设为 `frontend`，构建命令设为 `npm ci && npm run build`，发布目录设为 `dist`。在 EdgeOne Pages 或阿里云 ESA 的构建环境变量中设置：

```text
VITE_API_BASE_URL=https://api.example.com
```

该值是 FastAPI 的 HTTPS 公网 origin，不包含 `/api/v1`；前端会自动拼接 API 路由。每次修改该变量后需要重新构建并发布静态文件。不要把 DeepSeek Key 或数据库连接字符串配置到前端托管环境。

### 3. 验证部署

确认浏览器通过 HTTPS 加载托管前端，`https://api.example.com/api/v1/health` 可访问，CORS 白名单包含页面实际来源，前端请求指向正确 API 域名。生产环境不需要运行 Compose 的前端服务，也不需要在阿里云服务器安装 PostgreSQL。

## Docker Compose

根目录 `docker-compose.yml` 默认只定义 FastAPI，适用于服务器运行 API：

```sh
docker compose up --build backend
```

本地前后端联调使用 `--profile local` 增加 Vite 开发服务。Compose 不包含 PostgreSQL 服务。服务器生产部署前，应通过 Secret 注入 `DATABASE_URL`、`DEEPSEEK_API_KEY` 和正确的 `CORS_ORIGINS`。

## 环境变量与秘密管理

- 后端：必需 `DATABASE_URL`、`DEEPSEEK_API_KEY`；可选 `DEEPSEEK_BASE_URL`、`DEEPSEEK_MODEL`、`CORS_ORIGINS`。
- 前端构建：生产必需 `VITE_API_BASE_URL`，值为 FastAPI HTTPS 公网 origin；本地默认可使用 Vite 代理。
- `.env` 与 `.env.*` 已被根 `.gitignore` 忽略；`.env.example` 只含占位符。不要提交真实密钥或连接字符串。

## 人工部署事项

创建 Mini Atdemo 独立 Neon Project、配置其 pooled URL 和 DeepSeek Key；准备 API HTTPS 域名与前端托管域名；在双方分别配置 CORS 白名单和 `VITE_API_BASE_URL`。当前未创建 Neon Project、未连接或初始化数据库、未部署服务。
