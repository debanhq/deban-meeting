// Why a meeting ended on its own, or what of it was not saved (ended_<reason>), and
// the way to the Mac permission.
export const CAPTURE_STRINGS = {
  en: {
    ended_no_speech: 'The last meeting ended without recording any speech. Check system permissions and audio devices.',
    ended_stalled: 'This computer could not keep up: audio waited too long to reach Deban, and the last meeting ended early. Close busy programs and start again.',
    ended_interrupted: 'Audio capture was interrupted and the last meeting ended early. Check system permissions and audio devices.',
    ended_not_recorded: 'This meeting’s recording couldn’t be saved (your disk may be full). The transcript is kept. Free up disk space; if a backup of the recording was kept, Deban will try to recover it at the next start.',
    ended_not_recorded_no_text: 'This meeting’s recording couldn’t be saved (your disk may be full), and the transcript may be incomplete too. Free up disk space; if a backup of the recording was kept, Deban will try to recover it at the next start.',
    screenPermission: 'Screen & System Audio Recording',
    screenPermissionHint: 'Deban needs this to hear meeting audio. Deban may reopen after you change it.',
    openSystemSettings: 'Open System Settings',
  },
  ja: {
    ended_no_speech: '前の会議は、発言が一つも記録されないまま終了しました。システム権限と音声デバイスを確認してください。',
    ended_stalled: 'パソコンの処理が追いつかず、音声を Deban に送れない状態が続いたため、前の会議は途中で終了しました。負荷の高いアプリを閉じてから、もう一度開始してください。',
    ended_interrupted: '音声の取得が途切れたため、前の会議は途中で終了しました。システム権限と音声デバイスを確認してください。',
    ended_not_recorded: 'この会議の録音は保存できませんでした（ディスクがいっぱいの可能性があります）。文字の記録は残っています。ディスクの空き容量を増やしてください。録音のバックアップが残っていれば、次に Deban を起動したときにもう一度復元を試みます。',
    ended_not_recorded_no_text: 'この会議の録音は保存できませんでした（ディスクがいっぱいの可能性があります）。文字の記録にも抜けがあるかもしれません。ディスクの空き容量を増やしてください。録音のバックアップが残っていれば、次に Deban を起動したときにもう一度復元を試みます。',
    screenPermission: '画面収録とシステムオーディオ録音',
    screenPermissionHint: '会議の音声を聞き取るために必要です。変更すると Deban が開き直すことがあります。',
    openSystemSettings: 'システム設定を開く',
  },
  zh: {
    ended_no_speech: '上一场会议没有记录到任何发言就结束了。请检查系统权限和音频设备。',
    ended_stalled: '电脑处理不过来，声音太久没能送到 Deban，上一场会议提前结束了。请关掉占用电脑的程序后重新开始。',
    ended_interrupted: '声音采集中断，上一场会议提前结束了。请检查系统权限和音频设备。',
    ended_not_recorded: '这场会议的录音没能保存（磁盘可能满了），文字记录还在。请腾出磁盘空间；如果留有录音备份，下次启动 Deban 时会再试着恢复。',
    ended_not_recorded_no_text: '这场会议的录音没能保存（磁盘可能满了），文字记录也可能不完整。请腾出磁盘空间；如果留有录音备份，下次启动 Deban 时会再试着恢复。',
    screenPermission: '录屏与系统录音权限',
    screenPermissionHint: 'Deban 需要这项权限才能听到会议声音。修改后 Deban 可能会重新打开。',
    openSystemSettings: '打开系统设置',
  },
  'zh-Hant': {
    ended_no_speech: '上一場會議沒有記錄到任何發言就結束了。請檢查系統權限和音訊裝置。',
    ended_stalled: '電腦處理不過來，聲音太久沒能送到 Deban，上一場會議提前結束了。請關閉占用電腦資源的程式後重新開始。',
    ended_interrupted: '聲音擷取中斷，上一場會議提前結束了。請檢查系統權限和音訊裝置。',
    ended_not_recorded: '這場會議的錄音沒能儲存（磁碟可能滿了），文字記錄還在。請騰出磁碟空間；如果留有錄音備份，下次啟動 Deban 時會再試著復原。',
    ended_not_recorded_no_text: '這場會議的錄音沒能儲存（磁碟可能滿了），文字記錄也可能不完整。請騰出磁碟空間；如果留有錄音備份，下次啟動 Deban 時會再試著復原。',
    screenPermission: '螢幕與系統錄音權限',
    screenPermissionHint: 'Deban 需要這項權限才能聽到會議聲音。修改後 Deban 可能會重新開啟。',
    openSystemSettings: '打開系統設定',
  },
}
