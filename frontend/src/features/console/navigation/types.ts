type NavigationModule = {
  id: string;
  label_key: string;
  route: string;
};

export type NavigationWorkspace = {
  id: string;
  label_key: string;
  icon: string;
  route: string;
  modules: NavigationModule[];
};

export type NavigationSection = {
  id: string;
  label_key: string | null;
  workspaces: NavigationWorkspace[];
};

export type NavigationResponse = {
  sections: NavigationSection[];
  utilities: NavigationModule[];
};
