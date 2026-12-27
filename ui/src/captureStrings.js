// Why a meeting ended on its own (ended_<reason>), and the way to the Mac permission.
export const CAPTURE_STRINGS = {
  en: {
    ended_no_speech: 'The last meeting ended without recording any speech. Check system permissions and audio devices.',
    ended_stalled: 'This computer could not keep up: audio waited too long to reach Deban, and the last meeting ended early. Close busy programs and start again.',
    ended_interrupted: 'Audio capture was interrupted and the last meeting ended early. Check system permissions and audio devices.',
    ended_page_gone: 'No Deban window was connected to the meeting for about a minute, so it was ended. What was recorded up to then was kept.',
    screenPermission: 'Screen & System Audio Recording',
    screenPermissionHint: 'Deban needs this to hear meeting audio. Deban may reopen after you change it.',
    openSystemSettings: 'Open System Settings',
  },
  ja: {
    ended_no_speech: '前の会議は、発言が一つも記録されないまま終了しました。システム権限と音声デバイスを確認してください。',
    ended_stalled: 'パソコンの処理が追いつかず、音声を Deban に送れない状態が続いたため、前の会議は途中で終了しました。負荷の高いアプリを閉じてから、もう一度開始してください。',
    ended_interrupted: '音声の取得が途切れたため、前の会議は途中で終了しました。システム権限と音声デバイスを確認してください。',
    ended_page_gone: 'Deban の画面が1分ほど会議につながらなかったため、前の会議を終了しました。それまでの記録は保存されています。',
    screenPermission: '画面収録とシステムオーディオ録音',
    screenPermissionHint: '会議の音声を聞き取るために必要です。変更すると Deban が開き直すことがあります。',
    openSystemSettings: 'システム設定を開く',
  },
  zh: {
    ended_no_speech: '上一场会议没有记录到任何发言就结束了。请检查系统权限和音频设备。',
    ended_stalled: '电脑处理不过来，声音太久没能送到 Deban，上一场会议提前结束了。请关掉占用电脑的程序后重新开始。',
    ended_interrupted: '声音采集中断，上一场会议提前结束了。请检查系统权限和音频设备。',
    ended_page_gone: '大约一分钟没有任何 Deban 界面连上这场会议，上一场会议已结束。在那之前记录的内容保留了下来。',
    screenPermission: '录屏与系统录音权限',
    screenPermissionHint: 'Deban 需要这项权限才能听到会议声音。修改后 Deban 可能会重新打开。',
    openSystemSettings: '打开系统设置',
  },
  'zh-Hant': {
    ended_no_speech: '上一場會議沒有記錄到任何發言就結束了。請檢查系統權限和音訊裝置。',
    ended_stalled: '電腦處理不過來，聲音太久沒能送到 Deban，上一場會議提前結束了。請關閉占用電腦資源的程式後重新開始。',
    ended_interrupted: '聲音擷取中斷，上一場會議提前結束了。請檢查系統權限和音訊裝置。',
    ended_page_gone: '大約一分鐘沒有任何 Deban 畫面連上這場會議，上一場會議已結束。在那之前記錄的內容保留了下來。',
    screenPermission: '螢幕與系統錄音權限',
    screenPermissionHint: 'Deban 需要這項權限才能聽到會議聲音。修改後 Deban 可能會重新開啟。',
    openSystemSettings: '打開系統設定',
  },
}
