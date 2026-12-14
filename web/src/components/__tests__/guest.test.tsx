/** What a guest sees: the example manual and questions, nothing that changes the library. */

import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { Composer } from "../Composer";
import { DocBar } from "../DocBar";
import { EmptyChat } from "../EmptyChat";
import { Sidebar } from "../Sidebar";
import LoginPage from "@/app/login/page";
import { api, ApiError } from "@/lib/api";
import { MESSAGES } from "@/lib/i18n";
import { useStore } from "@/lib/store";
import type { DocMeta } from "@/lib/types";

const replace = vi.fn();
const router = { replace };
vi.mock("next/navigation", () => ({ useRouter: () => router }));
vi.mock("next/link", () => ({
  default: ({
    children,
    href,
  }: {
    children: React.ReactNode;
    href: string;
  }) => <a href={href}>{children}</a>,
}));

const sample = {
  doc_id: "s",
  name: "dc20-compressor-manual.pdf",
  status: "ready",
  pages: 10,
} as DocMeta;
const QUESTION = "What must I do before any service work?";
const original = useStore.getState();

beforeEach(() => {
  useStore.setState(
    {
      ...original,
      lang: "en",
      me: { auth: true, guest: true },
      docs: [sample],
      docsLoaded: true,
    },
    true,
  );
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  replace.mockClear();
});

const button = (name: string | RegExp) =>
  screen.queryByRole("button", { name });

describe("a guest's screen", () => {
  it("has the example questions and no way to add or remove a document", () => {
    render(
      <>
        <DocBar />
        <EmptyChat />
      </>,
    );
    expect(button(QUESTION)).toBeInTheDocument();
    expect(button("Add PDF")).not.toBeInTheDocument();
    expect(button(/^Remove /)).not.toBeInTheDocument();
    expect(screen.queryByText("Drop PDFs here")).not.toBeInTheDocument();
  });

  it("offers no upload, and says to wait, before the manual is ready", () => {
    useStore.setState({ docs: [] });
    render(
      <>
        <EmptyChat />
        <Composer />
      </>,
    );
    expect(screen.queryByText("Drop PDFs here")).not.toBeInTheDocument();
    expect(button("Try the example manual")).not.toBeInTheDocument();
    expect(screen.getByRole("textbox")).toHaveAttribute(
      "placeholder",
      MESSAGES.en.waitIndexing,
    );
  });

  it("has no chat history or eval link, and a way to sign in", () => {
    const signOut = vi.fn(async () => {});
    useStore.setState({ signOut });
    render(<Sidebar />);
    expect(
      screen.queryByRole("link", { name: /Eval/ }),
    ).not.toBeInTheDocument();
    expect(screen.queryByText("No chats yet")).not.toBeInTheDocument();
    expect(screen.getByText("Guest chats are not saved.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(signOut).toHaveBeenCalled();
  });
});

describe("a guest's store", () => {
  it("neither asks for saved chats nor saves one", async () => {
    vi.spyOn(api, "me").mockResolvedValue({ auth: true, guest: true });
    vi.spyOn(api, "documents").mockResolvedValue([sample]);
    const chats = vi.spyOn(api, "chats").mockResolvedValue([]);
    const save = vi.spyOn(api, "saveChat").mockResolvedValue();
    vi.spyOn(api, "ask").mockImplementation(async (_body, onEvent) =>
      onEvent({ name: "done", data: { model: "m", seconds: 1 } }),
    );
    await useStore.getState().start();
    await useStore.getState().ask(QUESTION);
    expect(useStore.getState().turns[0].status).toBe("done");
    expect(chats).not.toHaveBeenCalled();
    expect(save).not.toHaveBeenCalled();
  });

  it("says in the reader's language that today's questions are used up", async () => {
    vi.spyOn(api, "ask").mockRejectedValue(
      new ApiError(429, "guest_limit", 3600),
    );
    useStore.setState({ lang: "he" });
    await useStore.getState().ask(QUESTION);
    expect(useStore.getState().turns[0].error).toBe(MESSAGES.he.guestLimit);
  });
});

describe("the sign-in page", () => {
  beforeEach(() => {
    vi.spyOn(api, "me").mockRejectedValue(
      new ApiError(401, "Sign in required."),
    );
  });

  it("lets a visitor in as a guest when the server allows it", async () => {
    vi.spyOn(api, "health").mockResolvedValue({ guest: "on" });
    const enter = vi
      .spyOn(api, "guest")
      .mockResolvedValue({ auth: true, guest: true });
    render(<LoginPage />);
    fireEvent.click(
      await screen.findByRole("button", { name: "Try it as a guest" }),
    );
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/"));
    expect(enter).toHaveBeenCalled();
  });

  it("shows no guest button when guest mode is off", async () => {
    const health = vi.spyOn(api, "health").mockResolvedValue({ guest: "off" });
    render(<LoginPage />);
    await waitFor(() => expect(health).toHaveBeenCalled());
    expect(button("Try it as a guest")).not.toBeInTheDocument();
  });
});
