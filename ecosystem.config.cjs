const path = require('path');
const fs = require('fs');
const root = __dirname;
const windows = process.platform === 'win32';
const python = windows
  ? path.join(root, '.venv', 'Scripts', 'python.exe')
  : path.join(root, '.venv', 'bin', 'python');

if (!fs.existsSync(python)) {
  console.error(`Python virtualenv not found at ${python}. Create it and install requirements.txt first.`);
  process.exit(1);
}

module.exports = {
  apps: [
    {
      name: 'temp-mail-discord',
      cwd: root,
      script: path.join(root, 'bot.py'),
      interpreter: python,
      interpreter_args: '-u',
      instances: 1,
      exec_mode: 'fork',
      autorestart: true,
      watch: false,
      restart_delay: 5000,
      exp_backoff_restart_delay: 100,
      max_restarts: 20,
      min_uptime: '10s',
      max_memory_restart: '250M',
      time: true,
      env: { PYTHONUNBUFFERED: '1' },
    },
    {
      name: 'temp-mail-web',
      cwd: root,
      script: path.join(root, 'web.py'),
      interpreter: python,
      interpreter_args: '-u',
      instances: 1,
      exec_mode: 'fork',
      autorestart: true,
      watch: false,
      restart_delay: 5000,
      max_restarts: 20,
      min_uptime: '10s',
      max_memory_restart: '250M',
      time: true,
      env: { PYTHONUNBUFFERED: '1', WEB_PORT: '1112' },
    },
  ],
};
