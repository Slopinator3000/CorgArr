import { QueryClient, QueryClientProvider, useQuery, useQueryClient } from "@tanstack/react-query";
import { createContext, useContext, useState, type FormEvent } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, NavLink, Route, Routes } from "react-router-dom";
import { api, type User } from "./api";
import "./index.css";
import Collections from "./pages/Collections";
import Discover from "./pages/Discover";
import Import from "./pages/Import";
import Library from "./pages/Library";
import Packs from "./pages/Packs";
import Queue from "./pages/Queue";
import Requests from "./pages/Requests";
import Series from "./pages/Series";
import Settings from "./pages/Settings";
import Wanted from "./pages/Wanted";
import { Button, ErrorNote } from "./ui";

const UserContext = createContext<User>(null as unknown as User);
export const useUser = () => useContext(UserContext);

function SignIn({ setup }: { setup: boolean }) {
  const client = useQueryClient();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<unknown>(null);

  async function submit(event: FormEvent) {
    event.preventDefault();
    try {
      await api(setup ? "/auth/setup" : "/auth/login", { body: { username, password } });
      await client.invalidateQueries();
    } catch (e) {
      setError(e);
    }
  }

  return (
    <form onSubmit={submit} className="mx-auto mt-32 flex w-72 flex-col gap-3">
      <div className="flex items-center gap-3">
        <img src="/logo.svg" alt="" className="h-10 w-10" />
        <h1>CorgArr</h1>
      </div>
      <p className="text-sm text-muted">{setup ? "Create the admin account." : "Sign in to continue."}</p>
      <input placeholder="Username" value={username} onChange={(e) => setUsername(e.target.value)} autoFocus />
      <input placeholder="Password" type="password" value={password} onChange={(e) => setPassword(e.target.value)} />
      <Button tone="primary" disabled={!username || !password}>{setup ? "Create account" : "Sign in"}</Button>
      <ErrorNote error={error} />
    </form>
  );
}

function Shell({ user }: { user: User }) {
  const client = useQueryClient();
  const admin = user.role === "admin";
  // A full reload drops every cached answer of the old session and shows the sign-in page.
  const signOut = async () => { await api("/auth/logout", { method: "POST" }); client.clear(); window.location.assign("/"); };
  // Everyone lands on Discover and can follow their requests; the rest is for admins.
  const links = [
    ["/", "Discover"], ["/requests", "Requests"], ["/collections", "Collections"],
    ...(admin ? [["/library", "Library"], ["/wanted", "Wanted"], ["/queue", "Queue"], ["/packs", "Packs"], ["/import", "Import"], ["/settings", "Settings"]] : []),
  ];
  return (
    <UserContext.Provider value={user}>
      <div className="flex min-h-screen flex-col md:flex-row">
        <aside className="flex shrink-0 flex-col border-line bg-dark max-md:border-b md:sticky md:top-0 md:h-screen md:w-60 md:border-r">
          <div className="flex items-center gap-3 px-5 py-4">
            <img src="/logo.svg" alt="" className="h-8 w-8" />
            <span className="text-lg font-bold tracking-wide">CorgArr</span>
          </div>
          <nav className="flex md:flex-col max-md:overflow-x-auto">
            {links.map(([to, label]) => (
              <NavLink key={to} to={to} end={to === "/"}
                className={({ isActive }) => `border-brand px-5 py-3 text-[0.95rem] max-md:border-b-2 md:border-l-[3px] ${
                  isActive ? "bg-hover text-brand" : "border-transparent text-muted hover:bg-hover hover:text-ink"}`}>
                {label}
              </NavLink>
            ))}
          </nav>
          <div className="mt-auto flex items-center gap-2 border-line px-5 py-3 max-md:hidden md:border-t">
            <span className="min-w-0 flex-1 truncate text-sm text-muted">{user.username}</span>
            <Button onClick={signOut}>Sign out</Button>
          </div>
        </aside>
        <main className="min-w-0 flex-1 px-6 py-6">
          <div className="mx-auto max-w-6xl">
            <Routes>
              <Route path="/" element={<Discover />} />
              {admin && <Route path="/library" element={<Library />} />}
              <Route path="/series/:id" element={<Series />} />
              <Route path="/requests" element={<Requests />} />
              <Route path="/collections" element={<Collections />} />
              {admin && <Route path="/wanted" element={<Wanted />} />}
              {admin && <Route path="/queue" element={<Queue />} />}
              {admin && <Route path="/packs" element={<Packs />} />}
              {admin && <Route path="/import" element={<Import />} />}
              {admin && <Route path="/settings" element={<Settings />} />}
              <Route path="*" element={<p className="text-muted">Page not found.</p>} />
            </Routes>
            <p className="mt-8 text-sm md:hidden"><Button onClick={signOut}>Sign out {user.username}</Button></p>
          </div>
        </main>
      </div>
    </UserContext.Provider>
  );
}

function App() {
  const status = useQuery({ queryKey: ["auth-status"], queryFn: () => api<{ needs_setup: boolean }>("/auth/status") });
  const me = useQuery({ queryKey: ["me"], queryFn: () => api<User>("/auth/me"), retry: false });
  if (status.isLoading || me.isLoading) return null;
  if (status.error) return <div className="p-8"><ErrorNote error={status.error} /></div>;
  if (!me.data) return <SignIn setup={!!status.data?.needs_setup} />;
  return <Shell user={me.data} />;
}

const client = new QueryClient({ defaultOptions: { queries: { refetchOnWindowFocus: false, staleTime: 5_000 } } });

createRoot(document.getElementById("root")!).render(
  <QueryClientProvider client={client}>
    <BrowserRouter>
      <App />
    </BrowserRouter>
  </QueryClientProvider>,
);
