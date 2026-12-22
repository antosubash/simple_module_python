/**
 * The one result shape every `api.*` / `apiFetch` call resolves to (#504).
 * No English strings here: 422 errors are worded by `validationMessage`, and
 * callers map `detail` codes and fall back to their own translated copy (see
 * `useApiErrorToast`).
 */

import { type ValidationDetail, validationMessage } from './validation-messages';

export type FieldErrors = Record<string, string>;

export type ApiResult<T> =
  | {
      ok: true;
      status: number;
      headers: Headers;
      data: T;
      detail: null;
      fieldErrors: FieldErrors;
      error: null;
    }
  | {
      ok: false;
      /** 0 when the request never reached the server. */
      status: number;
      /** Response headers; empty for a network failure (`status: 0`). */
      headers: Headers;
      data: null;
      /** The server's `detail` when it is a string (a message or a stable code). */
      detail: string | null;
      /** 422 validation errors: the last `loc` element → last nonblank message, in the UI language. */
      fieldErrors: FieldErrors;
      /** The parsed error body, for codes that carry more than `detail`. */
      error: unknown;
    };

/** `status` of a request that never reached the server. */
export const NETWORK_FAILURE = 0;

function setField(out: FieldErrors, key: string, msg: string) {
  Object.defineProperty(out, key, {
    value: msg,
    enumerable: true,
    writable: true,
    configurable: true,
  });
}

function parseValidationDetail(
  status: number,
  body: unknown,
  fieldNames?: Set<string>,
): { fieldErrors: FieldErrors; formMessages: string[] } | null {
  const detail = (body as { detail?: unknown } | null)?.detail;
  if (status !== 422 || !Array.isArray(detail)) return null;
  const fieldErrors: FieldErrors = {};
  const formMessages: string[] = [];
  for (const item of detail as (ValidationDetail | string | null)[]) {
    const msg = typeof item === 'string' ? item : item ? validationMessage(item) : '';
    if (!msg.trim()) continue;
    const loc = typeof item === 'object' ? item?.loc : undefined;
    const locField = loc?.[loc.length - 1];
    const fieldKey = locField !== undefined ? String(locField) : null;
    if (fieldKey && (!fieldNames || fieldNames.has(fieldKey))) {
      setField(fieldErrors, fieldKey, msg);
    } else {
      formMessages.push(msg);
    }
  }
  return { fieldErrors, formMessages };
}

/**
 * Partition an API error's 422 validation detail array into matching
 * `fieldErrors` (last nonblank message per field) and unmatched form-level
 * messages, or `null` when the response is not a 422 detail array.
 */
export function partitionValidationErrors(
  result: Pick<ApiResult<unknown>, 'status' | 'error'>,
  fieldNames: Set<string>,
): { fieldErrors: FieldErrors; formMessages: string[] } | null {
  return parseValidationDetail(result.status, result.error, fieldNames);
}

export function success<T>(status: number, data: T, headers = new Headers()): ApiResult<T> {
  return { ok: true, status, headers, data, detail: null, fieldErrors: {}, error: null };
}

export function failure<T>(status: number, body: unknown, headers = new Headers()): ApiResult<T> {
  const detail = (body as { detail?: unknown } | null)?.detail;
  return {
    ok: false,
    status,
    headers,
    data: null,
    detail: typeof detail === 'string' ? detail : null,
    fieldErrors: parseValidationDetail(status, body)?.fieldErrors ?? {},
    error: body ?? null,
  };
}

/** Normalise an `openapi-fetch` call; a rejected fetch becomes `status: 0`. */
export async function apiResult<T, E>(
  call: Promise<{ data?: T; error?: E; response: Response }>,
): Promise<ApiResult<T>> {
  try {
    const { data, error, response } = await call;
    if (!response.ok) return failure<T>(response.status, error, response.headers);
    return success(response.status, data as T, response.headers);
  } catch {
    return failure<T>(NETWORK_FAILURE, null);
  }
}

/** Parse a raw response body: JSON when it is JSON, the text otherwise, null when empty. */
export async function readBody(response: Response): Promise<unknown> {
  const text = await response.text();
  if (!text) return null;
  try {
    return JSON.parse(text);
  } catch {
    return text;
  }
}
