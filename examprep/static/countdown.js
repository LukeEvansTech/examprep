// Ticks the exam clock once a second and goes to the player when it runs out, so the server
// ends the exam and shows the results. The time left comes from the server when the page is
// drawn; only time passed since then is measured here. performance.now() can stand still while
// the device sleeps, so the larger of it and the wall clock's difference is used: a device
// clock can then only bring the clock forward, and the player page shows the true time again.
// The server's deadline stays the only authority.
const timer = document.querySelector("[data-left-ms]");

if (timer) {
  const total = Number(timer.dataset.leftMs);
  const started = performance.now();
  const startedWall = Date.now();
  const tick = () => {
    const passed = Math.max(performance.now() - started, Date.now() - startedWall);
    const left = Math.max(0, total - passed);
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
  document.addEventListener("visibilitychange", tick);
  tick();
}
