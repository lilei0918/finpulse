import { useCallback, useEffect, useRef, useState } from "react";
import { useApp } from "../store";
import type { LiveNewsItem } from "../types";

interface Props {
  enabled: boolean;
  voice: string;
  rate: string;
}

/** 只播报近 3 分钟的资讯；开启播报时 WebSocket 可能先推历史快照。 */
const MAX_NEWS_AGE_MS = 3 * 60_000;
const EMOJI_RE = /[\u{1F000}-\u{1FAFF}\u{2600}-\u{27BF}\u{2B00}-\u{2BFF}\u{FE0F}\u{200D}]/gu;

function cleanSpeechText(value: string): string {
  return String(value || "")
    .replace(/<[^>]+>/g, " ")
    .replace(EMOJI_RE, " ")
    .replace(/[\[\]【】〔〕]/g, " ")
    .replace(/[#*_`>|]+/g, " ")
    .replace(/\s+/g, " ")
    .replace(/\s+([，。！？：；、,.!?;:])/g, "$1")
    .trim()
    .slice(0, 180);
}

/**
 * 实时资讯语音播报：后端 `/api/tts` 优先（Edge TTS），失败时浏览器
 * SpeechSynthesis 兜底。只在开关打开后播报「新收到」的 1ms/EQN 标题。
 */
export function NewsVoice({ enabled, voice, rate }: Props) {
  const one = useApp((s) => s.news1ms);
  const eqn = useApp((s) => s.newsEqn);
  // RSS/财联社/CNBC 等本地资讯不在 WebSocket store 里，轮询 same endpoint。
  const [rss, setRss] = useState<LiveNewsItem[]>([]);
  const seen = useRef<Set<string>>(new Set());
  const recentTexts = useRef<Map<string, number>>(new Map());
  const wasEnabled = useRef(false);
  const queue = useRef<LiveNewsItem[]>([]);
  const speaking = useRef(false);
  const timer = useRef<number | null>(null);
  const audio = useRef<HTMLAudioElement | null>(null);
  const abort = useRef<AbortController | null>(null);
  const objectUrl = useRef<string | null>(null);
  const speakNextRef = useRef<() => void>(() => undefined);

  const tokenOf = (item: LiveNewsItem) => `${item.provider || "news"}:${item.id}:${item.title}`;

  const scheduleNext = useCallback((delay = 300) => {
    if (timer.current != null) window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => speakNextRef.current(), delay);
  }, []);

  const cleanupAudio = useCallback(() => {
    if (audio.current) {
      audio.current.pause();
      audio.current.src = "";
      audio.current = null;
    }
    if (objectUrl.current) {
      URL.revokeObjectURL(objectUrl.current);
      objectUrl.current = null;
    }
  }, []);

  const fallbackSpeech = useCallback((text: string) => {
    if (typeof window === "undefined" || !("speechSynthesis" in window) ||
        typeof SpeechSynthesisUtterance === "undefined") return false;
    const utterance = new SpeechSynthesisUtterance(text);
    utterance.lang = "zh-CN";
    utterance.rate = 1.05;
    const zh = window.speechSynthesis.getVoices().find((item) => item.lang.toLowerCase().startsWith("zh"));
    if (zh) utterance.voice = zh;
    utterance.onend = () => {
      speaking.current = false;
      scheduleNext(queue.current.length ? 1200 : 300);
    };
    utterance.onerror = utterance.onend;
    window.speechSynthesis.speak(utterance);
    return true;
  }, [scheduleNext]);

  speakNextRef.current = () => {
    if (speaking.current) return;
    const next = queue.current.shift();
    if (!next) return;
    if (!enabled) return;
    const text = cleanSpeechText(next.title);
    if (!text) {
      scheduleNext(0);
      return;
    }
    speaking.current = true;
    abort.current?.abort();
    const controller = new AbortController();
    abort.current = controller;
    void fetch("/api/tts", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text, voice, rate }),
      signal: controller.signal,
    })
      .then(async (response) => {
        if (!response.ok) throw new Error(`tts ${response.status}`);
        const blob = await response.blob();
        if (!blob.size) throw new Error("empty audio");
        cleanupAudio();
        const url = URL.createObjectURL(blob);
        objectUrl.current = url;
        const player = new Audio(url);
        audio.current = player;
        player.onended = () => {
          speaking.current = false;
          cleanupAudio();
          scheduleNext(queue.current.length ? 1200 : 300);
        };
        player.onerror = () => {
          speaking.current = false;
          cleanupAudio();
          scheduleNext(300);
        };
        await player.play();
      })
      .catch((error) => {
        if ((error as Error)?.name === "AbortError") return;
        // 后端 Edge/Kokoro 都不可用时，退回系统语音，避免完全静默。
        const ok = fallbackSpeech(text);
        if (!ok) {
          speaking.current = false;
          scheduleNext(300);
        }
      });
  };

  useEffect(() => {
    if (!enabled) {
      setRss([]);
      return;
    }
    let alive = true;
    const load = async () => {
      try {
        const response = await fetch("/api/news/latest?limit=50", { cache: "no-store" });
        if (!response.ok) return;
        const data = await response.json();
        if (alive && Array.isArray(data.items)) setRss(data.items);
      } catch {
        /* RSS 暂时不可用不影响 1ms/EQN 播报 */
      }
    };
    void load();
    const timer = window.setInterval(load, 15_000);
    return () => { alive = false; window.clearInterval(timer); };
  }, [enabled]);

  useEffect(() => {
    const items = [...one, ...eqn, ...rss];
    if (!enabled) {
      wasEnabled.current = false;
      queue.current = [];
      abort.current?.abort();
      if (timer.current != null) window.clearTimeout(timer.current);
      cleanupAudio();
      if (typeof window !== "undefined" && "speechSynthesis" in window) {
        window.speechSynthesis.cancel();
      }
      speaking.current = false;
      return;
    }
    if (!wasEnabled.current) {
      // 打开开关时先把存量标记为已读，避免一开就播报历史积压。
      wasEnabled.current = true;
      seen.current = new Set(items.map(tokenOf));
      return;
    }
    const now = Date.now();
    const fresh = items.filter((item) => {
      const token = tokenOf(item);
      if (seen.current.has(token)) return false;
      seen.current.add(token);
      // 快照里可能包含刚开启播报前的历史资讯；太旧的只标记已读，不朗读。
      const rawTs = Number(item.ts || 0);
      const ts = rawTs > 1e12 ? rawTs : rawTs > 0 ? rawTs * 1000 : 0;
      if (!ts) return false;
      const age = now - ts;
      if (age < -60_000 || age > MAX_NEWS_AGE_MS) return false;
      // 同一标题在 10 分钟内只播一次；避免快照/重连后 id 变化导致重复朗读。
      const titleKey = String(item.title || "").replace(/\s+/g, " ").trim().slice(0, 160);
      const last = recentTexts.current.get(titleKey);
      if (last && now - last < 10 * 60_000) return false;
      if (titleKey) recentTexts.current.set(titleKey, now);
      return true;
    });
    if (!fresh.length) return;
    // 数组通常新在前；按时间正序入队，最多保留 5 条，防止开盘刷屏。
    for (const item of fresh.slice(0, 5).reverse()) queue.current.push(item);
    if (queue.current.length > 5) queue.current = queue.current.slice(-5);
    if (!speaking.current) scheduleNext(200);
  }, [one, eqn, rss, enabled, scheduleNext, cleanupAudio]);

  useEffect(() => () => {
    abort.current?.abort();
    if (timer.current != null) window.clearTimeout(timer.current);
    cleanupAudio();
    if (typeof window !== "undefined" && "speechSynthesis" in window) {
      window.speechSynthesis.cancel();
    }
  }, [cleanupAudio]);

  return null;
}
