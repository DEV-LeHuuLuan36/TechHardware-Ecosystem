import { describe, expect, it } from 'vitest';
import { normalizeUsername, normalizePassword } from '../services/api';

describe('auth input normalization (T45 §3)', () => {
  it('strips whitespace and NBSP and zero-width from username', () => {
    expect(normalizeUsername(' sales ')).toBe('sales');
    expect(normalizeUsername('\u00a0sales\u00a0')).toBe('sales');
    expect(normalizeUsername('S\u200ba\u200bL\u200bE\u200bS')).toBe('sales');
    expect(normalizeUsername('\ufeffsales')).toBe('sales');
  });

  it('lowercases the username', () => {
    expect(normalizeUsername('SALES')).toBe('sales');
    expect(normalizeUsername('Product_Admin')).toBe('product_admin');
  });

  it('strips password whitespace only at the ends', () => {
    expect(normalizePassword('  hello  ')).toBe('hello');
    expect(normalizePassword('\u00a0hello\u00a0')).toBe('hello');
    expect(normalizePassword('hello world  ')).toBe('hello world');
    expect(normalizePassword('correct horse battery staple')).toBe(
      'correct horse battery staple',
    );
  });

  it('returns empty string for None or empty input', () => {
    expect(normalizeUsername('')).toBe('');
    expect(normalizeUsername(null)).toBe('');
    expect(normalizeUsername(undefined)).toBe('');
    expect(normalizePassword('')).toBe('');
    expect(normalizePassword(null)).toBe('');
  });
});