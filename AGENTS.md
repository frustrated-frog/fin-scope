# AGENTS.md

本文件为 Codex（Codex.ai/code）在本仓库中处理代码时提供指导。

## 项目概览

FinScope 是一个本地优先的个人投资研究信息工作台。它用于建立稳定的信息获取渠道、在 Inbox 中检查抓取文章、识别跨日重复内容、生成每日研究简报，并将有价值的信息保存为可长期维护的 Markdown 知识笔记。

**核心原则：**
- 本项目有意避免公开热榜、运营干预后台和企业级发布链路
- 项目定位：个人学习、秋招项目展示，以及未来自媒体素材积累
- 中英文混合代码库（README/文档使用中文，代码使用英文）
- 开发代码时，必须要参考：项目开发规范与代码评审清单.md里面的开发规范

## 前端开发约定

前端默认只面向桌面浏览器，页面布局、交互设计和验收测试均以桌面端为准。仅在用户明确要求移动端支持时，才进行移动端适配与测试。

## 架构

**后端：** Java 21、Spring Boot 2.7、Maven 多模块、SQLite、Jsoup、Rome RSS
**前端：** React、TypeScript、Vite
**存储：** `data/finance.db`（SQLite）和 `data/vault/` 中的 Markdown 文件
**AI 扩展：** 兼容 OpenAI 的 `LlmChatClient`、文章解读 Agent、`agent_run` 调用轨迹

### 模块结构

```
backend/
  finscope-common/    通用工具，不包含业务逻辑
  finscope-domain/    领域模型和 DTO
  finscope-dao/       SQLite Repository 和 Schema 初始化
  finscope-rpc/       外部信源适配器（RSS/Web/X/Twitter）
  finscope-service/   业务编排、去重、简报、知识库、导出
  finscope-web/       REST Controller 和应用装配
```

**依赖方向：** `web -> service -> dao/rpc -> domain/common`
- Controller 不应直接调用 Repository
- 外部抓取统一通过 `SourceAdapter` 实现

### 核心流程

**文章摄取：**
```
SourceAdapter -> RawItem -> ArticleIngestCoordinator
  -> Article + 指纹 + 新意判定
  -> InsightCardGenerator
  -> insight_card
  -> Inbox / Daily Brief / Topic 流程
```

**信源适配器策略：**
```
Source 或手动 URL
  -> SourceAdapterRegistry
  -> 优先使用 URL 感知适配器（例如用于 x.com URL 的 XPostSourceAdapter）
  -> 回退到类型适配器（RSS/WEB）
  -> RawItem(title/url/summary/body/contentType/extractionMethod/qualityScore)
```

**知识沉淀：**
```
Article 或 Brief
  -> ArticleInterpretationAgent（如果已配置 LLM）
  -> TopicExtractor 回退方案
  -> TopicService
  -> SQLite 关联关系 + data/vault/topics/ 中的 Markdown 笔记
```

**关键扩展点：**
- `SourceAdapter`：无需修改编排逻辑即可增加新的 RSS/Web/API 信源
- `ArticleInterpretationAgent`：基于 LLM 的文章解读，支持回退方案
- `InsightCardGenerator`：将文章转换为洞察卡片（支持确定性规则或 Agent 输出）
- `NoveltyService`：识别跨日重复、后续进展和新事件
- `VaultWriter`：隔离 Markdown 持久化与数据库持久化

## Git 提交规范

- 提交信息必须使用英文 Conventional Commit 类型，并在其后添加中文描述：`<type>: <中文描述>`
- 类型标识必须保留英文，例如 `feat`、`fix`、`docs`、`refactor`、`test`、`chore` 或 `perf`
- 冒号后的主题应使用简洁中文，不得使用英文主题
- 正确示例：`feat: 增加有界研究模式`、`fix: 修复研究证据评测遗漏`、`docs: 补充研究证据深度方案`
- 错误示例：`feat: add bounded research modes`、`修复: 研究证据评测遗漏`
- 编码过程中，每完成一批可独立验证的改动，就应立即提交并推送到当前分支；不得将所有提交和推送拖延到任务结束时集中处理
- 除非有明确要求在当前分支开发，否则所有修改提交都应从 `main` 分支拉一个新分支进行开发
- 除非特别说明，否则不允许建立隔离树进行代码编写

## 常用命令

### 后端

```bash
# 启动后端（从项目根目录执行）
cd backend
mvn -pl finscope-web -am spring-boot:run

# 运行全部后端测试
cd backend && mvn test

# 运行指定模块测试
cd backend && mvn -pl finscope-service test
```

后端默认运行在 `http://localhost:8080`。

### 前端

```bash
# 安装依赖
cd frontend && npm install

# 启动开发服务器
cd frontend && npm run dev

# 运行测试
cd frontend && npm test

# 生产构建
cd frontend && npm run build
```

前端默认运行在 `http://localhost:5173`（如果端口被占用，则使用 5174）。
前端将 `/api` 代理到 `http://localhost:8080`。

### LLM/Agent 配置

本项目使用兼容 OpenAI 的 Chat Completions 接口，不绑定特定供应商。LLM API Key 按用户最新要求仅保存在用户主目录 `.config/finscope/llm.local.properties`，由 `spring.config.import` 加载；受版本管理的 `application.yml` 中 LLM `api-key` 必须为空。严禁将本地 LLM Key 写回仓库、文档或日志。搜索 Key 的现有配置不在本次迁移范围内。

除本地 LLM 密钥外，其他运行时设置直接写在 `application.yml` 中。切换模型或调整行情、采集参数时，应修改该文件中的固定值，并同步更新模型接入文档；不得把 API Key 复制到 README、设计文档或日志。

启用后：
- 新文章通过 `article-interpret` Agent 节点生成洞察卡片
- 每次调用都会在 Agent Runs 页面记录节点、状态、耗时和错误信息
- 如果模型调用失败，系统仍会保留抓取流程，并使用确定性回退方案

## 关键实现细节

### 文章摄取流程

`ArticleIngestCoordinator.ingest()` 负责编排：
1. 根据 `RawItem` 创建 Article
2. 生成 URL 指纹、标题归一化结果和正文 simhash
3. 通过 `NoveltyService` 进行新意判定
4. 通过 `InsightCardGenerator` 生成洞察卡片

### 信源适配器

以下三个适配器实现了 `SourceAdapter` 接口：
- `RssSourceAdapter`：通过 Rome 处理 RSS/Atom Feed
- `WebSourceAdapter`：通过 Jsoup 处理静态 HTML（不执行 JavaScript）
- `XPostSourceAdapter`：处理 X/Twitter 状态 URL，并优先使用面向 X 长文的公开 JSON 适配器

增加新站点时，应创建新的适配器，不要向 `UrlIngestService` 中添加逻辑。

### 洞察卡片

`InsightCardGenerator` 支持三种确定性模板：
- 财经新闻卡片
- 研究论文卡片
- 社交媒体长文卡片

它也可以消费 Agent 输出的结构化解读结果。

### 知识库结构

Markdown 文件存储在 `data/vault/` 中：
- `daily-briefs/`：每日简报 Markdown 文件
- `topics/`：主题知识笔记
- `terms/`：术语定义
- `learning-path/`：学习路径笔记

## 数据安全

**Git 已忽略：**
- `data/finance.db`（SQLite 数据库）
- `data/raw/`（原始抓取内容）
- `data/exports/`（导出包）
- `.env` 和 `*.local` 文件
- API Key（LLM Key 保存在工作区外，严禁加入 Git）

**严禁提交：** 公司内部数据、代码、凭据、专有 Prompt 或私有文档。LLM Key 不得提交，必须使用仓库外本地配置；现有搜索 Key 不得打印或复制到其他文件。

## 强制编码规范

以下规则是本项目的合入硬性要求，不得用个人偏好或通用最佳实践替换。开始编码前必须阅读《项目开发规范与代码评审清单.md》，完成修改后必须逐项自检。

### 依赖注入

- Spring Bean 的依赖必须采用注解字段注入：在 `private` 字段上使用 `@Autowired` 或 `@Resource`，并沿用相邻代码已经采用的注解方式。
- 禁止把 Spring Bean 依赖改为构造方法注入，禁止为了构造方法注入将依赖字段声明为 `final`，也禁止手动 `new` 业务 Bean 或在同一个类中混用字段注入与构造方法注入。
- 只有框架限制或该类型不是 Spring Bean 时才允许使用构造方法传递依赖；存在例外时必须先说明原因，不得自行改变项目既有注入风格。

### `if` 和 `for` 语句

- 所有 `if`、`else if`、`else`、传统 `for` 和增强 `for` 都必须使用完整大括号并展开书写，即使代码块中只有一条语句，或者只有 `return`、`break`、`continue`，也不得省略大括号。
- 禁止使用 `if (condition) return;`、`for (Item item : items) handle(item);` 等单行写法；条件、左大括号、语句体和右大括号必须按照项目格式分行书写。

```java
if (condition) {
    return;
}

for (Item item : items) {
    handle(item);
}
```

### 类、接口和枚举的代码落点

新建或移动类、接口、枚举前，必须先检查模块职责、依赖方向、相邻包中的同类文件以及实际使用方，确认代码落点后再实现。禁止为了就近使用或暂时通过编译，把类型随意放进当前模块、当前类或 `common`。

| 类型 | 应放位置 |
|---|---|
| 无业务逻辑的通用工具、基础类型、跨模块稳定常量 | `finscope-common` 对应的 `util`、`constant` 等包 |
| 跨模块复用的稳定枚举 | `finscope-common/src/main/java/com/finscope/common/enums/`；按业务域建立子包，例如 `financials`、`research`、`factorresearch` |
| 领域模型、领域规则、跨层内部 DTO | `finscope-domain` 对应的业务包 |
| Repository、SQLite 持久化和 Schema 初始化 | `finscope-dao` 对应的业务包 |
| 外部 HTTP/RPC/MQ 适配器及外部协议模型 | `finscope-rpc` 对应的业务包 |
| 业务编排、Agent、去重、简报、知识库和导出服务 | `finscope-service` 对应的业务包 |
| REST Controller、应用装配、Web 请求和响应对象 | `finscope-web` 的 `controller`、`config`、`request`、`response` 等包 |

- 需要被多个类或模块使用的枚举必须定义为独立文件，不得为了方便定义成某个 Service、Controller 或领域类的内部枚举。
- 仅服务于单个实现细节且不会跨类复用的私有类型，可以保留在所属类内；一旦承载领域状态、类型、来源或持久化取值等公共语义，就必须提升到正确的独立包中。
- 放置类型时必须保持依赖方向 `web -> service -> dao/rpc -> domain/common`，下层模块不得为了引用上层类型而产生反向依赖。

### 提交前自检

每批代码提交前必须检查：

1. Spring Bean 是否全部使用项目规定的注解字段注入，是否误加了构造方法注入。
2. 新增或修改的所有 `if`、`for` 是否完整展开了大括号。
3. 新增或移动的类、接口、枚举是否位于职责正确的模块和包，是否引入了反向依赖。
4. 是否已经对照《项目开发规范与代码评审清单.md》和相邻代码完成风格检查。

## 重要说明

- 处理信源适配器时，URL 感知适配器的优先级高于类型适配器
- Agent 回退方案是确定性的；即使 LLM 不可用，系统也绝不会阻断 Inbox 流程
- 所有外部 API 调用都应通过 `finscope-rpc` 模块
- SQLite 数据库路径是相对路径：从后端运行目录访问 `../data/finance.db`
- 前端采用 TypeScript 严格模式，并使用 Vite 提供快速开发体验

## 进行精准修改

修改现有代码时：

- 仅修改必要部分。
- 保持与现有风格和结构的一致。
- 移除因修改而不再使用的导入、变量或函数。
- 除非被要求不需要删改代码，否则要严谨地重构或删除无关的现有代码。

### 量化研发规划

涉及量化投资体系的下一步安排，先对照[专业量化投资体系建设规划](docs/quant/专业量化投资体系建设规划.md)。交付对应条目后更新状态、证据和剩余工作，新的用户决定优先。

### 量化工作台的桌面展示

- 在量化工作台内部使用横向分页。首屏交代所选实验、账户或证券、统计区间、基准和估值时点。
- 桌面终端深色主题的基底为 #0D151D，面板为 #14212B，分隔线为 #2D3E4B，交互强调色为 #438FE0。沿用项目主题变量，涨跌使用红涨绿跌，同时保留正负号。面板间距 8–12 px，面板标题 13–14 px，表格正文 12–13 px，指标标签 11–12 px。数字使用等宽数字并标明单位。
- 同页主图、明细和归因应共享选择。各账户独立核算，未知值展示缺失原因，指标明确样本门槛，回测、模拟与实时行情分别标注来源。
