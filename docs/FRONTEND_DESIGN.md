# 前端界面改造（2026-11-11）

## 模板来源

选用 shadcn/ui 官方 dashboard-01 作为设计参考：
https://github.com/shadcn-ui/ui/tree/main/apps/v4/registry/new-york-v4/blocks/dashboard-01

MIT 许可证：https://github.com/shadcn-ui/ui/blob/main/LICENSE.md

按 DataPilot 的 Analyze 流程重新实现导航、项目卡片和工作区布局；不整仓导入模板，不迁移到模板使用的 Tailwind v4，不引入 Tabler、Recharts 或模板的其他依赖。现有 Next.js 14、Tailwind v3、lucide-react、shadcn/Radix 与业务接口保持兼容。

## 界面约定

- 深蓝导航轨、靛蓝主色、浅灰工作背景、白色卡片，统一字号、间距、圆角和焦点状态。
- 项目页：数据资源侧栏 + 对话助手 + 独立工作区；结果与报告/代码/审批计划切换，保留组件状态与编辑草稿。报告不再被压在半屏下方，默认优先展示有效报告。
- 小于 1280px 可展开数据侧栏，小于等于 900px 切换对话/工作区；统计卡片与表格适配窄屏。
- 项目列表支持本地搜索、创建、进入、删除；登录和注册采用同一视觉语言。
- 长消息折叠，输入区标注快捷键；操作按钮有可访问名称，数据画像支持键盘打开。审批前不执行的业务规则不变。
- 基础 Button/Card/Badge/Tabs 修正为 Tailwind 3 支持的样式，Radix 选中状态使用 data-state。

## 验证

TypeScript 严格检查；本地浏览器检查 1280px 桌面与 390px 手机宽度；报告/统计/SQL、代码 SQL/R、数据画像、项目搜索与创建表单、登录注册页面。仅调整界面，不重跑 DeepSeek、不改变演示数据或当前分析产物。

最终结果：next build --no-lint 编译、类型检查和全部路由构建成功；git diff --check 通过。最终生产页面重新打开数据画像并关闭后，浏览器 error 日志为空。报告图片占位改为合法的行内元素，Button/DialogOverlay 使用 React 18 ref 转发。本地 3000 已恢复为构建后的前端。
