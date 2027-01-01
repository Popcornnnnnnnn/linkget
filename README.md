# LinkGet

**English** · [简体中文](README.zh-CN.md) · [Website](https://linkget.popcornnn.xyz) · [LINUX DO](https://linux.do/) · [MIT](LICENSE)

Save videos and photos to your Mac, or turn web pages into offline Markdown and HTML. LinkGet works with YouTube, Bilibili, Douyin, Xiaohongshu, X, WeChat articles and more.

## Install in one line

Run this in Terminal on a Mac with [Homebrew](https://brew.sh/).

```sh
brew install Popcornnnnnnnn/tap/linkget
```

**Or send this to your agent**

> Install LinkGet on this Mac with `brew install Popcornnnnnnnn/tap/linkget` if it's missing, run `linkget doctor --json`, and use the CLI for links. Skip the desktop app and MCP setup.

## Save your first link

Replace `URL` with your link. Keep the single quotes.

```sh
linkget 'URL' --folder ~/Downloads
```

| To do this | Run |
| --- | --- |
| Save photos or videos to Apple Photos | `linkget 'URL' --photos` |
| Archive a web page for offline reading | `linkget 'URL' --as article --folder ~/Downloads` |
| Extract audio only | `linkget 'URL' --audio --folder ~/Music` |
| Search your library | `linkget search 'keyword'` |

<details>
<summary>Watch LinkGet save a video clip and archive a page</summary>

![Saving a five-second video clip](docs/demos/save-video.gif)

![Archiving a page and listing the local files](docs/demos/save-article.gif)

Video from Blender’s [Big Buck Bunny](https://vimeo.com/1084537).

</details>

## For agents

Use the CLI first. Inspect the link offline, then save to the user's chosen folder. Check `ok` and `error` in the JSON result. For reproducible bugs, prepare a draft automatically and get permission before posting.

```sh
linkget inspect 'URL' --no-network --json
linkget 'URL' --folder ~/Downloads --non-interactive --json
```

The [agent guide](docs/AGENT_SKILL.md) covers batches, background reading, error handling and MCP.

## Report a problem

Run `linkget doctor` to check dependencies. If a download keeps failing, find its ID with `linkget tasks` and use it in place of `TASK_ID`.

```sh
linkget issue TASK_ID
```

This generates a local draft without source URLs, paths, cookies or logs. Once you approve public sharing, run `linkget issue TASK_ID --submit`. It uses the signed-in [GitHub CLI](https://cli.github.com/) to return an open issue with the same title or create one.

If your version lacks `issue` or you have no task ID, [report it manually](https://github.com/Popcornnnnnnnn/linkget/issues/new). Include your version, steps and symptoms. Remove private details.

## Learn more

- [Install and update](docs/INSTALL.md) · [Supported sites](docs/USAGE_REFERENCE.md#supported-sites) · [Command reference](docs/USAGE_REFERENCE.md) · [Transcription and reading](docs/READ.md)
- [Optional menu bar app](macos/MenuBar/README.md) · [Raycast](raycast/README.md) · [Finder sharing](docs/MAC_SHARE.md)

<details>
<summary>Optional · Ask your agent to configure MCP</summary>

Use this only if you want MCP. The prompt asks your agent to change its global configuration.

```text
Connect LinkGet to yourself. After that I can send you a link and you can download, read or search it for me.

LinkGet is a command-line tool on this Mac with a built-in MCP server (stdio):
- Command: linkget
- Arguments: mcp

Do this yourself. Don't ask me to edit files:
1. Check that the command runs. If it is missing, run brew install Popcornnnnnnnn/tap/linkget and use the installed path. If you can't run commands on this Mac, tell me and stop.
2. Work out which AI tool you are (set up only yourself, not other tools on this Mac), and add this MCP server the way that tool expects: name it linkget and make it available in every project. Look for an add command first (for example claude mcp add --scope user, codex mcp add or opencode mcp add). Otherwise edit its config file: back it up first and change only the linkget entry. If linkget is already there, update it instead of adding a second one. If you need permission, ask me for it rather than giving up.
3. If the tool doesn't support MCP, add a short note to its global instructions file: for links, run linkget with --non-interactive --json, and see linkget --help for usage.
4. Check the result: the configuration is in effect, and the MCP server starts and lists its tools. Don't download anything yet.
5. Then tell me briefly whether it worked, which file changed, and whether I need to restart or open a new chat.
```

</details>
