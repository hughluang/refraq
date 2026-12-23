export type RoleRow = {
  id: string;
  key: string;
  name: string;
  permissions: string[];
  locked: boolean;
  user_count: number;
  revision: number;
};

export type PermissionCatalogEntry = {
  key: string;
  description: string;
  group: string;
  access_level: "read" | "write" | "execute" | "manage_permissions";
  scope: string[];
  requires: string[];
  data_access: boolean;
  privileged: boolean;
  read_preset: boolean;
};

export type RoleFormValues = {
  key: string;
  name: string;
  permissions: string[];
};
