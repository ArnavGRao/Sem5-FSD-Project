import { Router } from 'express';
import {
  getHiddenTransactions,
  getTransactionHistory,
  hideTransactions,
  processTransfer,
  unhideTransactions,
} from '../services/transactions.js';
import {
  validateHideTransactions,
  validateTransfer,
  validateUnhideTransactions,
  validateViewHiddenTransactions,
} from '../validators/requests.js';

const router = Router();

router.post('/transfer', async (req, res, next) => {
  try {
    const payload = validateTransfer(req.body);
    const transactionId = await processTransfer(payload);
    res.json({
      message: 'Transfer successful',
      transaction_id: transactionId,
    });
  } catch (err) {
    next(err);
  }
});

// Registered before /history/:vpa so /api/transactions/history/?vpa=... hits the query handler.
router.get('/history', async (req, res, next) => {
  try {
    const vpa = typeof req.query.vpa === 'string' ? req.query.vpa : '';
    const rows = await getTransactionHistory(vpa);
    res.json(rows);
  } catch (err) {
    next(err);
  }
});

router.get('/history/:vpa', async (req, res, next) => {
  try {
    const rows = await getTransactionHistory(req.params.vpa);
    res.json(rows);
  } catch (err) {
    next(err);
  }
});

router.post('/hide', async (req, res, next) => {
  try {
    const payload = validateHideTransactions(req.body);
    const result = await hideTransactions(payload);
    res.json(result);
  } catch (err) {
    next(err);
  }
});

router.post('/unhide', async (req, res, next) => {
  try {
    const payload = validateUnhideTransactions(req.body);
    const result = await unhideTransactions(payload);
    res.json(result);
  } catch (err) {
    next(err);
  }
});

router.post('/hidden', async (req, res, next) => {
  try {
    const payload = validateViewHiddenTransactions(req.body);
    const rows = await getHiddenTransactions(payload);
    res.json(rows);
  } catch (err) {
    next(err);
  }
});

export default router;
