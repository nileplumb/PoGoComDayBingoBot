// PM2 process file:  pm2 start ecosystem.config.js
// Runs the bot with this folder's virtual environment (create it first: python3 -m venv .venv && .venv/bin/pip install -r requirements.txt)
module.exports = {
  apps: [
    {
      name: "bingo-bot",
      cwd: __dirname,
      script: ".venv/bin/python",
      args: "-m bingobot",
      interpreter: "none", // `script` is already an executable, so PM2 must not wrap it in node
      autorestart: true,
      max_restarts: 20,
      min_uptime: "20s",
      restart_delay: 5000,
      time: true, // timestamp PM2's own log lines
      env: { PYTHONUNBUFFERED: "1" },
    },
  ],
};
