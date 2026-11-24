import { Router } from 'express';
import { authenticateUser } from '../services/users.js';
import { validateLogin } from '../validators/requests.js';

const router = Router();

router.post('/login', async (req, res, next) => {
  try {
    const payload = validateLogin(req.body);
    const result = await authenticateUser(payload);
    res.json(result);
  } catch (err) {
    next(err);
  }
});

export default router;
