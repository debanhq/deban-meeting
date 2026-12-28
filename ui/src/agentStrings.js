// The words of the card in Settings that lets agents look up meetings, as marketing
// wrote them (TEXTS-mcp.md). Traditional Chinese has its own table: converted from
// the Simplified one it would say the mainland's words.
export const AGENT_STRINGS = {
  zh: {
    name: '允许 agent 查会议',
    on: '能查全部会议，文字会发给 agent 的服务商',
    copy: '复制给 {name} 的命令',
    copied: '已复制',
    move: '先把应用移到“应用程序”文件夹，再重新打开',
  },
  'zh-Hant': {
    name: '允許 agent 查會議',
    on: '能查全部會議，文字會傳送給 agent 的服務供應商',
    copy: '複製給 {name} 的指令',
    copied: '已複製',
    move: '先把這個 App 移到「應用程式」檔案夾，再重新打開',
  },
  ja: {
    name: 'エージェントに会議の検索を許可',
    on: 'すべての会議を検索でき、文字はエージェントの提供元に送信されます',
    copy: '{name} 用のコマンドをコピー',
    copied: 'コピーしました',
    move: 'アプリを「アプリケーション」フォルダに移動してから、開き直してください',
  },
  en: {
    name: 'Let agents look up meetings',
    on: 'They can search all meetings. The text goes to the agent’s provider.',
    copy: 'Copy the command for {name}',
    copied: 'Copied',
    move: 'Move the app to the Applications folder, then reopen it',
  },
}

export const agentText = (language) => AGENT_STRINGS[language] || AGENT_STRINGS.en

// The agents a command can be copied for: the server's key and the product's name.
export const AGENTS = [['claude', 'Claude Code'], ['codex', 'Codex'], ['orca', 'Orca']]
