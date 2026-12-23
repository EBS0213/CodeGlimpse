/* 앱 화면의 시계와 소식을 무대가 정한 시각에 맞춘다. 앱 코드는 바꾸지 않는다. */
(() => {
  addEventListener('error', e => webkit.messageHandlers.trouble.postMessage(e.message + ' ' + e.lineno));
  addEventListener('unhandledrejection', e => webkit.messageHandlers.trouble.postMessage(String(e.reason)));
  if (window === top) return;

  let time = 0, calls = [];
  const began = new Map(), listeners = {};
  performance.now = () => time;
  window.requestAnimationFrame = run => calls.push(run);
  window.EventSource = class { addEventListener(kind, run) { listeners[kind] = run; } };

  window.demo = {
    news(kind, data) { listeners[kind]?.({ data: JSON.stringify(data) }); },
    /* 시계를 time까지 넘긴다. 움직임이 끝났으면 true */
    tick(to) {
      time = to;
      const now = calls;
      calls = [];
      for (const run of now) run(time);
      let ended = false;
      for (const a of document.getAnimations()) {
        if (a.playState === 'finished') continue;
        if (!began.has(a)) { began.set(a, time); a.pause(); }
        const at = time - began.get(a);
        if (at >= a.effect.getComputedTiming().endTime) { a.finish(); ended = true; } else a.currentTime = at;
      }
      return ended;
    },
  };
})();
