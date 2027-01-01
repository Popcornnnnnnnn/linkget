# LinkGet

[English](README.md) · **简体中文** · [官网](https://linkget.popcornnn.xyz) · [LINUX DO](https://linux.do/) · [MIT](LICENSE)

粘贴链接，把视频、图片存到 Mac，或把文章保存成能离线阅读的 Markdown 和 HTML。支持 B 站、YouTube、抖音、小红书、X、微信公众号等。

## 一行安装

在 Mac 上安装 [Homebrew](https://brew.sh/) 后，打开终端运行下面的命令。

```sh
brew install Popcornnnnnnnn/tap/linkget
```

**也可以把这句话发给 Agent**

> 请在这台 Mac 上用 `brew install Popcornnnnnnnn/tap/linkget` 安装 LinkGet，已安装就跳过，运行 `linkget doctor --json` 自检，之后直接用 CLI 处理链接。无需安装客户端或配置 MCP。

## 保存第一个链接

把引号里的 `URL` 换成你的链接，保留单引号。

```sh
linkget 'URL' --folder ~/Downloads
```

| 想做什么 | 运行 |
| --- | --- |
| 把照片或视频存进 Apple「照片」 | `linkget 'URL' --photos` |
| 把网页保存为离线文章 | `linkget 'URL' --as article --folder ~/Downloads` |
| 只提取音频 | `linkget 'URL' --audio --folder ~/Music` |
| 搜索保存记录 | `linkget search '关键词'` |

<details>
<summary>看演示 · 保存视频片段和离线文章</summary>

![保存五秒视频片段](docs/demos/save-video.gif)

![保存网页并查看本地文件](docs/demos/save-article.gif)

视频素材来自 Blender 的[《Big Buck Bunny》](https://vimeo.com/1084537)。

</details>

## 给 Agent

优先用 CLI。先离线识别链接，再按用户指定的目录保存。读取 JSON 里的 `ok` 和 `error` 判断结果。遇到可复现的问题，自动准备 Issue 草稿，经用户同意后再提交。

```sh
linkget inspect 'URL' --no-network --json
linkget 'URL' --folder ~/Downloads --non-interactive --json
```

[Agent 指南](docs/AGENT_SKILL.md) 介绍批量下载、后台阅读、错误处理和 MCP。

## 遇到问题

先运行 `linkget doctor` 检查依赖。如果下载反复失败，用 `linkget tasks` 找到任务 ID，替换下面的 `TASK_ID`。

```sh
linkget issue TASK_ID
```

这一步只在本机生成草稿，不包含原始链接、文件路径、Cookie 或日志。确认可以公开后，运行 `linkget issue TASK_ID --submit`。已登录的 [GitHub CLI](https://cli.github.com/) 会先查找同名的开放 Issue，找到就返回链接，否则新建。

如果当前版本没有 `issue` 命令，或没有任务 ID，可以[手动反馈](https://github.com/Popcornnnnnnnn/linkget/issues/new)。请写明版本、操作步骤和出错现象，隐去私人信息。

## 更多用法

- [安装与更新](docs/INSTALL.md) · [支持的站点](docs/USAGE_REFERENCE.md#supported-sites) · [命令参考](docs/USAGE_REFERENCE.md) · [转录与阅读](docs/READ.md)
- [可选的菜单栏客户端](macos/MenuBar/README.md) · [Raycast](raycast/README.md) · [访达分享](docs/MAC_SHARE.md)

<details>
<summary>可选 · 让 Agent 配置 MCP</summary>

仅在需要 MCP 时使用。下面的提示会让 Agent 修改自身的全局配置。

```text
请把 LinkGet 接到你自己身上。装好以后，我发链接给你，你就能直接下载、阅读和搜索。

LinkGet 是这台 Mac 上的命令行工具，自带 MCP server（stdio）：
- 命令：linkget
- 参数：mcp

请你自己完成，不要让我手动改文件：
1. 确认命令能运行。如果找不到，先执行 brew install Popcornnnnnnnn/tap/linkget，再用装好的路径。如果你运行不了这台 Mac 上的命令，直接告诉我，到此为止。
2. 判断你自己是哪个 AI 工具（只装给你自己，不管电脑上的其他工具），用它自己的方式添加这个 MCP server：名字叫 linkget，对所有项目生效。先看它有没有添加命令（例如 claude mcp add --scope user、codex mcp add、opencode mcp add）；没有就改它的配置文件，改之前先备份，只动 linkget 这一项。已经添加过就更新，不要重复。需要权限就向我申请，不要直接放弃。
3. 如果这个工具不支持 MCP，就在它的全局说明文件里加一小段：处理链接时运行 linkget，每次带上 --non-interactive --json，用法看 linkget --help。
4. 检查结果：确认配置已生效，并且这个 MCP server 能启动、能列出工具。先不要下载任何东西。
5. 最后简单告诉我：装好了没有，改了哪个文件，要不要重启或新开对话。
```

</details>
