/// <reference types="vite/client" />

declare module "*.module.css" {
  const classes: { readonly [key: string]: string };
  export default classes;
}

interface ImportMetaEnv {
  /** Address of the TeachOnce back end. Defaults to http://localhost:8000. */
  readonly VITE_TEACHONCE_API_URL?: string;
}
