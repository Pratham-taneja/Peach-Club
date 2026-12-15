import 'dotenv/config';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import express from 'express';
import cookieParser from 'cookie-parser';
import session from 'express-session';
import connectRoutes from './routes/connect.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const CREATOR_LOGIN_DIR = path.resolve(__dirname, '../..');
const LANDING_DIR = path.resolve(__dirname, '../../../peachclub-final');

const app = express();
app.set('trust proxy', 1); // behind a tunnel / load balancer
app.use(express.json());
app.use(cookieParser(process.env.COOKIE_SECRET));
app.use(
  session({
    // Use a Postgres or Redis session store in production (the default memory store leaks and resets on restart)
    secret: process.env.SESSION_SECRET,
    resave: false,
    saveUninitialized: false,
    cookie: {
      httpOnly: true,
      sameSite: 'lax',
      secure: process.env.NODE_ENV === 'production',
      maxAge: 30 * 24 * 3600 * 1000,
    },
  })
);

app.use('/api/connect', connectRoutes);
app.get('/api/health', (_req, res) => res.json({ ok: true }));

// Serve creator-login and landing assets on the same origin so OAuth state & session cookies work cleanly.
app.use(
  '/creator-login',
  express.static(CREATOR_LOGIN_DIR, {
    index: 'index.html',
    setHeaders: (res, filePath) => {
      if (filePath.includes(`${path.sep}peachclub-social-connect${path.sep}`)) {
        res.status(404).end();
      }
    },
  })
);
app.use('/peachclub-final', express.static(LANDING_DIR, { index: 'index.html' }));
app.get('/', (_req, res) => res.redirect('/creator-login/'));

const port = Number(process.env.PORT) || 3000;
app.listen(port, () => console.log(`PeachClub API on :${port}`));
