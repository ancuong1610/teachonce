import { readFile } from 'node:fs/promises';
import { packet, startSession, stopSession } from '../src/session.mjs';
const config = JSON.parse(await readFile('config/recorder.json', 'utf8'));
const session = startSession('Static contract check'); stopSession(session); packet(session);
console.log('Static contract smoke check passed');
