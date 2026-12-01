// Ticks the exam clock once a second and goes to the player when it runs out, so the server
// ends the exam and shows the results. The time left comes from the server when the page is
// drawn and is counted down with performance.now(), never the device clock, so a wrong device
// clock cannot shorten or extend the exam. The server's deadline stays the only authority.
const timer = document.querySelector("[data-left-ms]");

if (timer) {
  const total = Number(timer.dataset.leftMs);
  const started = performance.now();
  const tick = () => {
    const left = Math.max(0, total - (performance.now() - started));
    const minutes = Math.floor(left / 60000);
    const seconds = String(Math.floor((left % 60000) / 1000)).padStart(2, "0");
    timer.textContent = `${minutes}:${seconds} left`;
    if (left <= 0) {
      clearInterval(ticking);
      // a moment late, so the server's clock has passed the deadline too
      setTimeout(() => window.location.assign(timer.dataset.playUrl), 500);
    }
  };
  const ticking = setInterval(tick, 1000);
  tick();
}
