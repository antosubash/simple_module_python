export interface ApiToken {
  id: string;
  kind: 'personal' | 'service';
  name: string;
  prefix: string;
  scopes: string[];
  roles: string[];
  owner_user_id: string | null;
  owner_email: string | null;
  tenant_id: string | null;
  created_at: string | null;
  expires_at: string;
  last_used_at: string | null;
  revoked_at: string | null;
}

export interface ScopeGroup {
  name: string;
  label: string;
  scopes: { key: string; label: string }[];
}

/** Props both pages receive for their create form. */
export interface TokenFormProps {
  tokens: ApiToken[];
  pagination: { limit: number; offset: number; has_more: boolean };
  scopes: string[];
  /** `scopes` grouped and labelled from the permission catalogue. */
  scope_groups?: ScopeGroup[];
  max_lifetime_days: number;
  expiry_presets: number[];
}

export interface CreatePayload {
  name: string;
  scopes: string[];
  roles?: string[];
  expires_in_days: number;
}

export type TokenStatus = 'active' | 'revoked' | 'expired';

export function tokenStatus(token: ApiToken, now: number = Date.now()): TokenStatus {
  if (token.revoked_at) return 'revoked';
  if (new Date(token.expires_at).getTime() <= now) return 'expired';
  return 'active';
}
