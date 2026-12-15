# 为项目网站验证 Search Console

该步骤需要维护者自己的 Google Search Console 账号。当前未完成验证，也没有读取搜索展示、点击或索引报告。

1. 打开 [Google Search Console](https://search.google.com/search-console/welcome)，选择 **URL-prefix / 网址前缀** 属性。
2. 输入完整项目网址：`https://nanboy-ronan.github.io/awesome-medical-ai-papers/`。保留项目路径和末尾斜杠；不需要控制 `github.io` 的 DNS。
3. 如果尚未验证，选择 **HTML tag / HTML 标记**，复制 Google 给出的 `<meta name="google-site-verification" content="…">`。只需提供这段用于公开网页的验证标签，不要提供密码、会话 cookie 或 API 密钥。把它部署到首页 `<head>` 后，再在 Search Console 点击“验证”。
4. 验证成功后，在 **Sitemaps / 站点地图** 中提交：`https://nanboy-ronan.github.io/awesome-medical-ai-papers/sitemap.xml`。
5. 用 **URL Inspection / 网址检查** 依次检查首页、`conferences/neurips/2026/` 和 `reading-guide/`，分别记录“已发现”“可抓取”和“已编入索引”的实际状态；必要时请求编入索引。
6. 等报告出现数据后，记录代表查询的展示、点击、CTR 和对应页面。网站新部署完成时没有数据是可能的，不应填成“零访问”或承诺马上收录。

若账号已经验证过本项目或其父级属性，优先使用现有权限，不重复创建属性。没有必要为了验证这个项目转移域名或更改 DNS。

GitHub 仓库的 Social preview 是另一项设置。若需要自定义仓库分享卡，在仓库 Settings 的 Social preview 中使用 [新版图片](../site/assets/social-card-2022-2026.jpg)；网站的 Open Graph 图已经通过配置引用它。

参考：[Google Search Console 入门](https://developers.google.com/search/docs/monitor-debug/search-console-start)、[验证所有权](https://support.google.com/webmasters/answer/9008080)、[站点地图提交](https://developers.google.com/search/docs/crawling-indexing/sitemaps/build-sitemap)。
