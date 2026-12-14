import { request } from "@playwright/test";

// Signs in once and keeps the session cookie, so tests do not hit the login rate limit. The
// account is the fake server's throwaway one (api/scripts/fake_server.py), not a real credential.
export const STATE = "e2e/.auth.json";

export default async function globalSetup() {
  const api = await request.newContext();
  const response = await api.post("http://localhost:8001/auth/login", {
    data: { email: "dev@doclens.test", password: "dev-only-password" },
  });
  if (!response.ok())
    throw new Error(`fake server sign-in failed: ${response.status()}`);
  await api.storageState({ path: STATE });
  await api.dispose();
}
