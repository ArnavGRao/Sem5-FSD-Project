import cors from 'cors';
import express from 'express';
import accountsRouter from './routes/accounts.js';
import authRouter from './routes/auth.js';
import healthRouter from './routes/health.js';
import transactionsRouter from './routes/transactions.js';
import usersRouter from './routes/users.js';
import { ServiceError } from './utils/serviceError.js';

const ALLOWED_ORIGIN_REGEX = /^https?:\/\/(localhost|127\.0\.0\.1|172\.(1[6-9]|2\d|3[0-1])\.\d+\.\d+)(:\d+)?$/;

export function createApp() {
  const app = express();

  app.use(
    cors({
      origin: ALLOWED_ORIGIN_REGEX,
      credentials: true,
    }),
  );
  app.use(express.json());

  app.use('/', healthRouter);
  app.use('/api/auth', authRouter);
  app.use('/api/users', usersRouter);
  app.use('/api/accounts', accountsRouter);
  app.use('/api/transactions', transactionsRouter);

  app.use((err, _req, res, _next) => {
    if (err instanceof SyntaxError && err.status === 400 && 'body' in err) {
      res.status(400).json({ detail: 'Invalid JSON payload.' });
      return;
    }

    if (err instanceof ServiceError) {
      res.status(err.statusCode).json({ detail: err.detail });
      return;
    }

    console.error('Unhandled Express error:', err);
    res.status(500).json({ detail: 'Internal server error.' });
  });

  return app;
}
