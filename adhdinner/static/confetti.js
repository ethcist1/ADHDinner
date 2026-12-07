// Little celebration for the thank-you page: a soft two-note ding and ~4s of confetti.
(function () {
  function ding() {
    try {
      var Ctx = window.AudioContext || window.webkitAudioContext;
      if (!Ctx) return;
      var ctx = new Ctx();
      [[880, 0, 0.5], [1318.5, 0.12, 0.8]].forEach(function (n) {
        var osc = ctx.createOscillator(), gain = ctx.createGain(), t = ctx.currentTime + n[1];
        osc.type = "sine";
        osc.frequency.value = n[0];
        gain.gain.setValueAtTime(0.0001, t);
        gain.gain.exponentialRampToValueAtTime(0.2, t + 0.02);
        gain.gain.exponentialRampToValueAtTime(0.0001, t + n[2]);
        osc.connect(gain);
        gain.connect(ctx.destination);
        osc.start(t);
        osc.stop(t + n[2] + 0.05);
      });
    } catch (e) { /* browsers may block sound until the page has been clicked */ }
  }

  function confetti() {
    var canvas = document.getElementById("confetti");
    if (!canvas || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    var ctx = canvas.getContext("2d");
    var colors = ["#d9480f", "#f08c00", "#2f9e44", "#1c7ed6", "#ae3ec9", "#e64980"];
    function resize() { canvas.width = window.innerWidth; canvas.height = window.innerHeight; }
    resize();
    window.addEventListener("resize", resize);

    var pieces = [];
    for (var i = 0; i < 160; i++) {
      pieces.push({
        x: Math.random() * canvas.width,
        y: -20 - Math.random() * canvas.height * 0.6,
        w: 6 + Math.random() * 6, h: 8 + Math.random() * 8,
        vx: -1.5 + Math.random() * 3, vy: 2 + Math.random() * 3.5,
        rot: Math.random() * 6.28, vr: -0.2 + Math.random() * 0.4,
        color: colors[i % colors.length]
      });
    }
    var start = null;
    function frame(now) {
      if (start === null) start = now;
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      var alive = false;
      pieces.forEach(function (p) {
        p.x += p.vx; p.y += p.vy; p.rot += p.vr;
        if (p.y < canvas.height + 20) alive = true;
        ctx.save();
        ctx.translate(p.x, p.y);
        ctx.rotate(p.rot);
        ctx.fillStyle = p.color;
        ctx.fillRect(-p.w / 2, -p.h / 2, p.w, p.h);
        ctx.restore();
      });
      if (alive && now - start < 6000) requestAnimationFrame(frame);
      else ctx.clearRect(0, 0, canvas.width, canvas.height);
    }
    requestAnimationFrame(frame);
  }

  ding();
  confetti();
})();
