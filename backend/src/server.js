import { createApp } from './app.js';
import { closeClient, ensureDatabaseSetup } from './config/db.js';
import { getConfig } from './config/env.js';

const { port, host } = getConfig();

try {
  await ensureDatabaseSetup();
} catch (err) {
  console.warn(
    'MongoDB setup deferred because database is unreachable at startup:',
    err instanceof Error ? err.message : String(err),
  );
}

const app = createApp();
const server = app.listen(port, host, () => {
  console.log(`Express backend listening on http://${host}:${port}`);
});

async function shutdown(signal) {
  console.log(`Received ${signal}; shutting down Express backend...`);
  server.close(async () => {
    await closeClient();
    process.exit(0);
  });
}

process.on('SIGINT', () => shutdown('SIGINT'));
process.on('SIGTERM', () => shutdown('SIGTERM'));
