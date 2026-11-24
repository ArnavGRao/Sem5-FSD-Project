import { Router } from 'express';
import { getDatabase } from '../config/db.js';

const router = Router();

router.get('/health', (_req, res) => {
  res.json({ status: 'ok', service: 'backend' });
});

router.get('/health/db', async (_req, res) => {
  try {
    const db = await getDatabase();
    await db.command({ ping: 1 });
    res.json({ status: 'ok', database: 'connected' });
  } catch (err) {
    res.json({
      status: 'error',
      database: 'not connected',
      details: err instanceof Error ? err.message : String(err),
    });
  }
});

export default router;
