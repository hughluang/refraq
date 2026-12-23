export type UserStatus = "active" | "disabled";

export type UserRoleRef = {
  id: string;
  key: string;
  name: string;
};

export type UserRow = {
  id: string;
  account: string;
  display_name: string;
  email: string | null;
  locale: string;
  display_timezone: string | null;
  roles: UserRoleRef[];
  roles_revision: number;
  status: UserStatus;
  identity_source: "local" | "oidc";
  last_login_at: string | null;
};

export type UserCreateValues = {
  account: string;
  display_name: string;
  password: string;
  role_ids: string[];
};
