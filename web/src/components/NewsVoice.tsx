import { useCallback, useEffect, useRef } from "react";
import { useApp } from "../store";
import type { LiveNewsItem } from "../types";

/**
 * 实时资讯语音播报：只在开关打开后播报「新收到」的 1ms/EQN 标题。
 * 用 SpeechSynthesis，不依赖外部 TTS 服务；Windows 会使用系统中文语音。
 */
export function NewsVoice({ enabled }: { enabled: boolean }) {
  const one = useApp((s) => s.news1ms);
  const eqn = useApp((s) => s.newsEqn);
  const seen = useRef<Set<string>>(new Set());
  const wasEnabled = useRef(false);
  const queue = useRef<LiveNewsItem[]>([]);
  const speaking = useRef(false);
  const timer = useRef<number | null>(null);
  const speakNextRef = useRef<() => void>(() => undefined);

  const tokenOf = (item: LiveNewsItem) => `${item.provider || "news"}:${item.id}:${item.title}`;

  const scheduleNext = useCallback((delay = 900) => {
    if (timer.current != null) window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => speakNextRef.current(), delay);
  }, []);

  speakNextRef.current = () => {
    if (speaking.current) return;
    const next = queue.current.shift();
    if (!next) return;
    if (!enabled || typeof window === "undefined" || !("speechSynthesis" in window) ||
        typeof SpeechSynthesisUtterance === "undefined") {
      return;
    }
    const text = String(next.title || "").replace(/\s+/g, " ").trim().slice(0, 180);
    if (!text) {
      scheduleNext(0);
      return;
    }
    const synth = window.speechSynthesis;
    speaking.current = true;
    const utterance = new SpeechSynthesisUtterance(text);
    utterance.lang = "zh-CN";
    utterance.rate = 1.05;
    utterance.pitch = 1;
    const zh = synth.getVoices().find((voice) => voice.lang.toLowerCase().startsWith("zh"));
    if (zh) utterance.voice = zh;
    const done = () => {
      speaking.current = false;
      scheduleNext(queue.current.length ? 1200 : 300);
    };
    utterance.onend = done;
    utterance.onerror = done;
    synth.speak(utterance);
  };

  useEffect(() => {
    const items = [...one, ...eqn];
    if (!enabled) {
      wasEnabled.current = false;
      queue.current = [];
      if (timer.current != null) window.clearTimeout(timer.current);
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
    const fresh = items.filter((item) => {
      const token = tokenOf(item);
      if (seen.current.has(token)) return false;
      seen.current.add(token);
      return true;
    });
    if (!fresh.length) return;
    // 数组通常新在前；按时间正序入队，最多保留 5 条，防止开盘刷屏。
    for (const item of fresh.slice(0, 5).reverse()) queue.current.push(item);
    if (queue.current.length > 5) queue.current = queue.current.slice(-5);
    if (!speaking.current) scheduleNext(200);
  }, [one, eqn, enabled, scheduleNext]);

  useEffect(() => () => {
    if (timer.current != null) window.clearTimeout(timer.current);
    if (typeof window !== "undefined" && "speechSynthesis" in window) {
      window.speechSynthesis.cancel();
    }
  }, []);

  return null;
}
