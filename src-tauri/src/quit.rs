//! What quitting asks and when it stops waiting. No window or process here, and nothing
//! but the standard library, so CI tests this file on its own:
//! `rustc --edition 2021 --test src-tauri/src/quit.rs`.

use std::time::{Duration, Instant};

/// A service that does not get anything more written in this long is asked about again.
pub const PATIENCE: Duration = Duration::from_secs(300);
/// After "quit now", how long the recording is waited for before the app leaves.
pub const LAST_WAIT: Duration = Duration::from_secs(30);

/// What the service says before the app quits.
#[derive(Debug, Default, PartialEq)]
pub struct Busy {
    pub archiving: bool, // a meeting that has ended is still being worked on
    pub meeting: bool,   // one is running
    pub unfinished: u32, // stretches of speech not written down yet
}

/// Reads the answer to the status request. None for anything but a proper answer,
/// which is not the same as nothing being left.
pub fn parse_busy(answer: &str) -> Option<Busy> {
    let status = answer.lines().next()?;
    if !status.starts_with("HTTP/") || status.split_whitespace().nth(1) != Some("200") {
        return None;
    }
    let number: String = answer.split_once("\"unfinished\":")?.1.chars().take_while(char::is_ascii_digit).collect();
    Some(Busy {
        archiving: answer.contains("\"archiving\":[") && !answer.contains("\"archiving\":[]"),
        meeting: answer.contains("\"state\":\"recording\"") || answer.contains("\"state\":\"paused\""),
        unfinished: number.parse().ok()?,
    })
}

#[derive(Debug, PartialEq)]
pub enum Question {
    Nothing,
    Summary,                // only a summary is left: quitting loses nothing
    Unwritten(Option<u32>), // speech to be written down; None: it is not known
}

/// `serving` is false while the service is still starting: it holds nothing then.
pub fn question_for(serving: bool, busy: Option<&Busy>) -> Question {
    match busy {
        _ if !serving => Question::Nothing,
        None => Question::Unwritten(None),
        Some(busy) if busy.unfinished > 0 => Question::Unwritten(Some(busy.unfinished)),
        Some(busy) if busy.archiving => Question::Summary,
        Some(_) => Question::Nothing,
    }
}

#[derive(Debug, PartialEq)]
pub enum Step {
    Wait,
    Leave,            // nothing unwritten: the service can finish alone
    Ask(Option<u32>), // nothing has moved for long: the person says whether to go on
}

/// While the person has chosen to wait.
pub struct Waiting {
    left: Option<u32>,
    since: Instant,
}

impl Waiting {
    pub fn new(now: Instant) -> Self {
        Waiting { left: None, since: now }
    }

    /// What the service last said is left; None if it did not say.
    pub fn seen(&mut self, unfinished: Option<u32>, now: Instant) {
        if unfinished.is_some() && unfinished != self.left {
            self.left = unfinished;
            self.since = now;
        }
    }

    pub fn step(&self, now: Instant) -> Step {
        if now.saturating_duration_since(self.since) < PATIENCE {
            Step::Wait
        } else if self.left == Some(0) {
            Step::Leave
        } else {
            Step::Ask(self.left)
        }
    }

    pub fn keep_waiting(&mut self, now: Instant) {
        self.since = now;
    }
}

pub struct Texts {
    pub title: &'static str,
    pub summary: &'static str,
    pub also_meeting: &'static str, // added when another meeting is running
    // Answered with Yes (wait), No (quit now) or Cancel. {n} is the count.
    pub unwritten: &'static str,
    pub unknown: &'static str,
    // Asked again, Yes (keep waiting) or No (quit now).
    pub stalled: &'static str,
    pub stalled_unknown: &'static str,
}

pub fn texts(lang: &str) -> Texts {
    match lang {
        "zh" => Texts {
            title: "会议还在整理",
            summary: "现在退出，已经写下来的文字记录会保留；没做完的总结，下次打开 Deban Meeting 时补做。现在退出吗？",
            also_meeting: "正在开的这场会也会结束。",
            unwritten: "还有 {n} 段话没写下来。要等处理完再退出吗？\n\n是：先写进文字记录，再退出。\n否：现在退出，这些话不会出现在文字记录里；已经写下来的内容会保留。\n取消：不退出。\n\n没做完的总结，下次打开 Deban Meeting 时补做。",
            unknown: "Deban Meeting 没有回应，不确定是不是还有话没写下来。要等处理完再退出吗？\n\n是：写完后退出。\n否：现在退出，还没写下来的话会丢掉。\n取消：不退出。",
            stalled: "还有 {n} 段话没写下来，已经 5 分钟没有进展。请检查磁盘空间。要继续等吗？\n\n是：继续等。\n否：现在退出，这些话会丢掉。",
            stalled_unknown: "Deban Meeting 已经 5 分钟没有回应，可能还有没写下来的话。要继续等吗？\n\n是：继续等。\n否：现在退出，没写下来的话会丢掉。",
        },
        "zh-Hant" => Texts {
            title: "會議還在整理",
            summary: "現在結束，已經寫下來的逐字稿會保留；沒做完的總結，下次開啟 Deban Meeting 時補做。現在結束嗎？",
            also_meeting: "正在開的這場會議也會結束。",
            unwritten: "還有 {n} 段話沒有寫下來。要處理完再結束嗎？\n\n是：先寫進逐字稿，再結束。\n否：現在結束，這些話不會出現在逐字稿裡；已經寫下來的內容會保留。\n取消：不結束。\n\n沒做完的總結，下次開啟 Deban Meeting 時補做。",
            unknown: "Deban Meeting 沒有回應，不確定是不是還有話沒寫下來。要處理完再結束嗎？\n\n是：寫完後結束。\n否：現在結束，還沒寫下來的話會遺失。\n取消：不結束。",
            stalled: "還有 {n} 段話沒有寫下來，已經 5 分鐘沒有進展。請檢查磁碟空間。要繼續等嗎？\n\n是：繼續等。\n否：現在結束，這些話會遺失。",
            stalled_unknown: "Deban Meeting 已經 5 分鐘沒有回應，可能還有沒寫下來的話。要繼續等嗎？\n\n是：繼續等。\n否：現在結束，沒寫下來的話會遺失。",
        },
        "ja" => Texts {
            title: "会議の処理がまだ終わっていません",
            summary: "今終了しても、記録済みの文字起こしは残ります。まだ終わっていないまとめは、次に Deban Meeting を開いたときに作成します。終了しますか？",
            also_meeting: "現在進行中の会議も終了します。",
            unwritten: "まだ記録できていない発言が {n} 件あります。処理してから終了しますか？\n\nはい：文字起こしに入れてから終了します。\nいいえ：今すぐ終了します。この分は文字起こしに入りません。記録済みの内容は残ります。\nキャンセル：終了しません。\n\nまだ終わっていないまとめは、次に Deban Meeting を開いたときに作成します。",
            unknown: "Deban Meeting から応答がないため、まだ記録できていない発言があるかどうか分かりません。処理してから終了しますか？\n\nはい：記録してから終了します。\nいいえ：今すぐ終了します。まだ記録できていない分は失われます。\nキャンセル：終了しません。",
            stalled: "まだ記録できていない発言が {n} 件あります。5 分間まったく進んでいません。ディスクの空き容量を確認してください。このまま待ちますか？\n\nはい：このまま待ちます。\nいいえ：今すぐ終了します。この分は失われます。",
            stalled_unknown: "Deban Meeting から 5 分間応答がありません。まだ記録できていない発言があるかもしれません。このまま待ちますか？\n\nはい：このまま待ちます。\nいいえ：今すぐ終了します。記録できていない分は失われます。",
        },
        _ => Texts {
            title: "The meeting is still being processed",
            summary: "If you quit now, what is already in the transcript is kept. An unfinished summary will be made the next time Deban Meeting opens. Quit now?",
            also_meeting: "The meeting now in progress will also end.",
            unwritten: "Pieces of speech not written down yet: {n}. Finish them before quitting?\n\nYes: add them to the transcript, then quit.\nNo: quit now. They will not be in the transcript; what is already written is kept.\nCancel: do not quit.\n\nAn unfinished summary will be made the next time Deban Meeting opens.",
            unknown: "Deban Meeting did not answer, so there may still be speech not written down. Finish before quitting?\n\nYes: write it down, then quit.\nNo: quit now. Anything not yet written is lost.\nCancel: do not quit.",
            stalled: "Pieces of speech not written down yet: {n}. Nothing has been written for five minutes. Check the disk space. Keep waiting?\n\nYes: keep waiting.\nNo: quit now and lose them.",
            stalled_unknown: "Deban Meeting has not answered for five minutes and may have speech still to write down. Keep waiting?\n\nYes: keep waiting.\nNo: quit now and lose it.",
        },
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn answer(status: &str, body: &str) -> String {
        format!("HTTP/1.1 {status}\r\ncontent-type: application/json\r\n\r\n{body}")
    }

    #[test]
    fn only_a_proper_answer_counts() {
        let body = r#"{"state":"recording","archiving":[3],"ui_lang":"zh","unfinished":12}"#;
        assert_eq!(parse_busy(&answer("200 OK", body)), Some(Busy { archiving: true, meeting: true, unfinished: 12 }));
        let idle = r#"{"state":"idle","archiving":[],"ui_lang":"","unfinished":0}"#;
        assert_eq!(parse_busy(&answer("200 OK", idle)), Some(Busy::default()));
        for broken in ["", "HTTP/1.1 500 Internal Server Error\r\n\r\n", "not http"] {
            assert_eq!(parse_busy(broken), None, "{broken}");
        }
        assert_eq!(parse_busy(&answer("500 Internal Server Error", body)), None);
        assert_eq!(parse_busy(&answer("200 OK", r#"{"state":"idle","archiving":[]}"#)), None);
        assert_eq!(parse_busy(&answer("200 OK", r#"{"unfinished":"#)), None);
    }

    #[test]
    fn no_answer_is_asked_about_and_never_taken_for_nothing() {
        assert_eq!(question_for(true, None), Question::Unwritten(None));
        assert_eq!(question_for(false, None), Question::Nothing);
        let busy = |archiving, unfinished| Busy { archiving, meeting: false, unfinished };
        assert_eq!(question_for(true, Some(&busy(true, 3))), Question::Unwritten(Some(3)));
        assert_eq!(question_for(true, Some(&busy(false, 1))), Question::Unwritten(Some(1)));
        assert_eq!(question_for(true, Some(&busy(true, 0))), Question::Summary);
        assert_eq!(question_for(true, Some(&busy(false, 0))), Question::Nothing);
    }

    #[test]
    fn unwritten_speech_is_never_left_without_asking() {
        let start = Instant::now();
        let later = |seconds| start + Duration::from_secs(seconds);
        let mut waiting = Waiting::new(start);
        assert_eq!(waiting.step(later(299)), Step::Wait);
        assert_eq!(waiting.step(later(300)), Step::Ask(None)); // never said anything
        waiting.seen(Some(5), later(200));
        assert_eq!(waiting.step(later(499)), Step::Wait);
        waiting.seen(Some(5), later(400)); // the same: no progress
        waiting.seen(None, later(450)); // no answer is not progress either
        assert_eq!(waiting.step(later(500)), Step::Ask(Some(5)));
        waiting.keep_waiting(later(600));
        assert_eq!(waiting.step(later(899)), Step::Wait);
        assert_eq!(waiting.step(later(900)), Step::Ask(Some(5)));
        waiting.seen(Some(4), later(950));
        assert_eq!(waiting.step(later(1000)), Step::Wait);
        waiting.seen(Some(0), later(1000));
        assert_eq!(waiting.step(later(1300)), Step::Leave);
    }

    #[test]
    fn every_language_counts_and_promises_no_recording() {
        for lang in ["zh", "zh-Hant", "ja", "en"] {
            let t = texts(lang);
            assert!(t.unwritten.contains("{n}") && t.stalled.contains("{n}"), "{lang}");
            assert!(!t.unknown.contains("{n}") && !t.stalled_unknown.contains("{n}"), "{lang}");
            for text in [t.summary, t.unwritten, t.unknown, t.stalled, t.stalled_unknown] {
                for claim in ["录音", "錄音", "録音", "recording"] {
                    assert!(!text.contains(claim), "{lang} {claim}");
                }
            }
        }
    }
}
