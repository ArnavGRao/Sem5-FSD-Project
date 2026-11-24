import { Router } from 'express';
import { addBalance, createAccount, getAccountDetails } from '../services/accounts.js';
import { ServiceError } from '../utils/serviceError.js';
import { validateAccountCreate, validateAddBalance } from '../validators/requests.js';

const router = Router();

router.post('/create', async (req, res, next) => {
  try {
    const payload = validateAccountCreate(req.body);
    const accountId = await createAccount(payload);
    res.status(201).json({
      message: 'Account created successfully.',
      account_id: accountId,
    });
  } catch (err) {
    next(err);
  }
});

router.get('/:account_id', async (req, res, next) => {
  try {
    const details = await getAccountDetails(req.params.account_id);
    res.json(details);
  } catch (err) {
    next(err);
  }
});

router.post('/:account_id/add-balance', async (req, res, next) => {
  try {
    const payload = validateAddBalance(req.body);
    const pathAccountId = req.params.account_id;
    if (payload.account_id !== null && payload.account_id !== pathAccountId) {
      throw new ServiceError(400, 'Path account_id does not match request body.');
    }

    const result = await addBalance(pathAccountId, payload.amount);
    res.json({
      message: 'Balance added successfully.',
      ...result,
    });
  } catch (err) {
    next(err);
  }
});

export default router;
