import path from 'node:path';
import { fileURLToPath } from 'node:url';
import dotenv from 'dotenv';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

dotenv.config({ path: path.resolve(__dirname, '../../.env') });

export function getConfig() {
  return {
    port: Number(process.env.PORT || 8000),
    host: process.env.HOST || '0.0.0.0',
    mongoUri: process.env.MONGO_URI || 'mongodb://127.0.0.1:27017',
    mongoDbName: process.env.MONGO_DB_NAME || 'UPI_System',
  };
}
