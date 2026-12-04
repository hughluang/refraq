export type RouteAlias = {
  path: string;
  action: string;
};

export type ModuleRoutes = {
  /** Null for identity-only modules with no Console page (e.g. tokens in Account Center). */
  list: string | null;
  create?: string | null;
  edit?: string | null;
  show?: string | null;
  aliases?: RouteAlias[];
};

/** One permission, or any of the listed permissions. */
export type PermissionRequirement = string | readonly string[];

export type ModuleActions = {
  list: PermissionRequirement;
  create?: PermissionRequirement | null;
  edit?: PermissionRequirement | null;
  delete?: PermissionRequirement | null;
  show?: PermissionRequirement | null;
  sample?: PermissionRequirement | null;
};

export type ModuleIdentity = {
  id: string;
  label_key: string;
  /** Kebab-case Tabler icon name. Null when the seed omits one. */
  icon?: string | null;
  routes: ModuleRoutes;
  actions: ModuleActions;
};

export type ModuleIdentitiesResponse = {
  modules: ModuleIdentity[];
};

export type MatchedModuleAction = {
  resource: string;
  action: string;
};
