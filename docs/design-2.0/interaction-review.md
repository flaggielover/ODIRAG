# ODIRAG Design 2.1 · 交互审阅

本次迭代从 `832f310` 开始。原有 [Design 2.0 记录](README.md) 保留首轮截图、路由和评测出处。

## 从观察到实现

| 浏览器观察 | ODIRAG 的改动 |
| --- | --- |
| [Anthropic](https://www.anthropic.com/) 的 Inside Anthropic 片头先画出透视网格，云层中央再展开标题。 | 首屏从读者手里的书出发，让纸页沿河谷上升、折成飞鸟。可在画面上横拖，或用进度条和键盘逐帧查看。另有夜景和两种抽象线稿。 |
| [Claude 首页](https://claude.com/) 和 [登录页](https://claude.ai/) 用一侧人物短片衬托另一侧操作区。[产品概览](https://claude.com/product/overview) 的片段在工作场景与任务之间切换。 | 登录表单与插画并排，小屏优先显示表单。插画只在视区内运行，尊重减弱动效偏好。 |
| [Claude Code](https://claude.com/product/claude-code) 在介绍旁展示产品操作。[Engineering](https://www.anthropic.com/engineering) 以同一组几何语言连接多篇文章。 | 缩短首屏，增加四幅可跳转的小插画。移除检索段 155vh 的固定滚动距离，改为并排试算和检索推演。用户可以暂停、逐步执行或直接选择阶段。 |

插画源文件在 [render-landscape.mjs](../../frontend/scripts/render-landscape.mjs)。从 frontend 目录运行 `node scripts/render-landscape.mjs` 可使用已有的 Playwright Chromium 重绘日夜两张 WebP。浏览器按需加载底图，只在运行时绘制纸页、飞鸟、镜头和抽象线稿。无外部素材请求，无新增依赖。

## 复核路径

1. 在 `/overview` 选择 2024 年。120 万元支出按 10% 估算为 12 万元。拉到 400 万元时应触发 20 万元上限。核对原文中的第六、七条，再查时间轴、知识图谱与版本对照。草案没有确定生效日，不能应用到试算。青屿市的政策、检索候选、分步推演与计算均为合成示例。
2. 在工程质量区切换点阵分组，检查 58 道获答、32 道误拒答、10 道正确拒答。每个点只表示数量，位置不对应题号。来源为 [Gold 第 16 次历史评测](../../EVALUATION.md)，质量门槛未通过。
3. 登录后在仪表盘切换四个指标，检查分母、分子与详情入口。在文档列表先筛选，再打开连续阅读。正文通过现有文档详情接口按需读取。
4. 在问答页切换提问方向，选择已审核且已索引的文档生成草稿。选择草稿不会发出检索请求，提交后才执行现有问答流程。建议依据文档标题生成，不会自动把检索范围限制到这一篇文档。
5. 在 frontend 目录运行 `npm run lint`、`npm run type-check`、`npm test`、`npm run build` 和 `npm run test:e2e`。真实栈验证按 [E2E 说明](../../frontend/e2e/README.md) 单独运行，使用隔离的环境和演示账号。
