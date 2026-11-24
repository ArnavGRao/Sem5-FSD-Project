import { Router } from 'express';
import { registerUser } from '../services/users.js';
import { validateUserRegistration } from '../validators/requests.js';

const router = Router();

router.post('/register', async (req, res, next) => {
  try {
    const payload = validateUserRegistration(req.body);
    const userId = await registerUser(payload);
    res.status(201).json({
      message: 'User registered successfully.',
      user_id: userId,
    });
  } catch (err) {
    next(err);
  }
});

export default router;
