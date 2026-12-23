export type IdentityProviderProtocol = "oidc";
export type AdmissionMode = "manual" | "auto_all" | "auto_groups";
export type ScimSubjectSource = "external_id" | "user_name";

export type GroupMapping = {
  external_group: string;
  group_key: string;
};

export type ScimToken = {
  id: string;
  provider_id: string;
  name: string;
  prefix: string;
  last_used_at: string | null;
  created_at: string;
};

export type IdentityProvider = {
  id: string;
  protocol: IdentityProviderProtocol;
  display_name: string;
  issuer: string;
  enabled: boolean;
  console_sso_enabled: boolean;
  admission_mode: AdmissionMode;
  auto_provision: boolean;
  group_claim: string;
  group_allowlist: string[];
  group_mappings: GroupMapping[];
  scim_subject_source: ScimSubjectSource;
  default_role_id: string | null;
  scopes: string[];
  client_id: string;
  client_secret_configured: boolean;
  bound_user_count: number;
  oauth_client_count: number;
  active_scim_token_count: number;
  callback_url: string | null;
  created_at: string | null;
  updated_at: string | null;
};

export type IdentityProviderWrite = {
  protocol?: IdentityProviderProtocol;
  display_name: string;
  enabled: boolean;
  issuer?: string;
  console_sso_enabled: boolean;
  client_id?: string;
  client_secret?: string;
  scopes?: string[];
  admission_mode: AdmissionMode;
  auto_provision: boolean;
  group_claim?: string;
  group_allowlist?: string[];
  group_mappings?: GroupMapping[];
  scim_subject_source?: ScimSubjectSource;
  default_role_id?: string | null;
};

export type IdentityProviderTestResult = {
  issuer: string;
  authorization_endpoint: string;
  token_endpoint: string;
  jwks_uri: string;
  authorization_response_iss_parameter_supported: boolean;
  group_claim: string;
};

export type PublicAuthProvider = {
  id: string;
  display_name: string;
  protocol: IdentityProviderProtocol;
};

export type PendingFederatedIdentity = {
  id: string;
  issuer: string;
  account_hint: string;
  display_name: string | null;
  email: string | null;
  groups: string[];
  admission_reason: string;
  attempt_count: number;
  first_seen_at: string;
  last_attempt_at: string;
  expires_at: string;
  subject: string;
  provider_id: string | null;
};

export type ClaimPendingBody =
  | { user_id: string }
  | {
      create_user: {
        account: string;
        display_name: string;
        email: string | null;
        role_ids: string[];
      };
    };
