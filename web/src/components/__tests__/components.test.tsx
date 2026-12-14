import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ConfidenceBadge, ToolsUsed } from "../AnswerDetails";
import { EmptyChat } from "../EmptyChat";
import { Sidebar } from "../Sidebar";
import { TurnView } from "../TurnView";
import { useStore } from "@/lib/store";
import { applyEvent, newTurn } from "@/lib/turn";
import type { Claim, DocMeta, Turn } from "@/lib/types";

vi.mock("next/link", () => ({
  default: ({
    children,
    href,
  }: {
    children: React.ReactNode;
    href: string;
  }) => <a href={href}>{children}</a>,
}));

const claim: Claim = {
  text: "Inspect every 500 hours.",
  chunk_id: "c1",
  doc_id: "d1",
  doc_name: "manual.pdf",
  page: 1,
  quote: "must be inspected every 500 operating hours",
  method: "exact",
  score: 100,
  rects: [],
};

function answered(method: "exact" | "fuzzy"): Turn {
  let turn = newTurn("t", "how often?");
  turn = applyEvent(turn, "stage", { name: "retrieve", seconds: 0.02 });
  turn = applyEvent(turn, "stage", {
    name: "draft",
    seconds: 1.4,
    model: "groq/gpt-oss-120b",
  });
  turn = applyEvent(turn, "stage", { name: "verify", claimed: 1, verified: 1 });
  turn = applyEvent(turn, "claim", { ...claim, method });
  return applyEvent(turn, "done", { model: "groq/gpt-oss-120b", seconds: 1.5 });
}

beforeEach(() => useStore.setState({ lang: "en" }));
afterEach(cleanup);

describe("ConfidenceBadge", () => {
  it("says High and explains it when every quote is exact", () => {
    render(<ConfidenceBadge turn={answered("exact")} />);
    expect(screen.getByText("Confidence: High")).toBeInTheDocument();
    expect(
      screen.getByText("1 of 1 claims have an exact quote"),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Why?" }));
    expect(screen.getByText(/found word for word/)).toBeInTheDocument();
  });

  it("says Medium when a quote only matched approximately", () => {
    render(<ConfidenceBadge turn={answered("fuzzy")} />);
    expect(screen.getByText("Confidence: Medium")).toBeInTheDocument();
  });

  it("speaks Hebrew when the language is Hebrew", () => {
    useStore.setState({ lang: "he" });
    render(<ConfidenceBadge turn={answered("exact")} />);
    expect(screen.getByText("רמת ביטחון: גבוהה")).toBeInTheDocument();
  });
});

describe("ToolsUsed", () => {
  it("lists the steps that ran with their time, and marks the rest skipped", () => {
    let abstained = newTurn("t", "q");
    abstained = applyEvent(abstained, "stage", {
      name: "retrieve",
      seconds: 0.03,
    });
    abstained = applyEvent(abstained, "abstain", {
      reason: "nothing_relevant",
      nearby: [],
    });
    render(<ToolsUsed turn={abstained} />);
    expect(screen.getByText("Qdrant hybrid search 0.03s")).toBeInTheDocument();
    expect(screen.getByText("Model · skipped")).toBeInTheDocument();
    expect(screen.getByText("Quote check · skipped")).toBeInTheDocument();
    expect(screen.getByText("PDF locate · skipped")).toBeInTheDocument();
  });

  it("shows the section lookup only when the answer followed a pointer", () => {
    const { rerender } = render(<ToolsUsed turn={answered("exact")} />);
    expect(screen.queryByText(/Section lookup/)).not.toBeInTheDocument();
    let followed = answered("exact");
    followed = applyEvent(followed, "stage", {
      name: "lookup",
      seconds: 0.35,
      titles: ["Replacing the tunnel heating coils"],
      pages: [48],
    });
    rerender(<ToolsUsed turn={followed} />);
    expect(screen.getByText("Section lookup 0.35s")).toBeInTheDocument();
  });

  it("names the model that drafted the answer", () => {
    render(<ToolsUsed turn={answered("exact")} />);
    expect(screen.getByText("Model gpt-oss-120b 1.4s")).toBeInTheDocument();
    expect(screen.getByText("Quote check 1/1")).toBeInTheDocument();
  });
});

describe("TurnView sources", () => {
  it("tags a claim that comes from a picture, and not one that comes from text", () => {
    const fromPicture = applyEvent(answered("exact"), "claim", {
      ...claim,
      quote: "Letter V marks the shut-off valve",
      kind: "picture",
    });
    const { rerender } = render(<TurnView turn={answered("exact")} />);
    expect(screen.queryByText(/from a picture/)).not.toBeInTheDocument();
    rerender(<TurnView turn={fromPicture} />);
    expect(screen.getByText(/from a picture/)).toBeInTheDocument();
  });
});

describe("TurnView copy", () => {
  it("copies where the clipboard API is missing, as on a server reached over HTTP", () => {
    const command = vi.fn(() => true);
    document.execCommand = command;
    Object.defineProperty(navigator, "clipboard", {
      value: undefined,
      configurable: true,
    });
    render(<TurnView turn={answered("exact")} />);
    fireEvent.click(
      screen.getByRole("button", { name: "Copy with citations" }),
    );
    expect(command).toHaveBeenCalledWith("copy");
  });
});

describe("EmptyChat example", () => {
  const original = useStore.getState();
  afterEach(() => {
    useStore.setState(original, true);
    vi.unstubAllGlobals();
  });

  it("loads the example manual through the normal upload", async () => {
    const upload = vi.fn<(files: File[]) => Promise<void>>(async () => {});
    const fetcher = vi.fn(async () => new Response("%PDF"));
    vi.stubGlobal("fetch", fetcher);
    useStore.setState({ docs: [], docsLoaded: true, upload });
    render(<EmptyChat />);
    fireEvent.click(
      screen.getByRole("button", { name: "Try the example manual" }),
    );
    await waitFor(() => expect(upload).toHaveBeenCalled());
    expect(fetcher).toHaveBeenCalledWith(
      "/samples/dc20-compressor-manual.pdf",
    );
    expect(upload.mock.calls[0][0][0].name).toBe("dc20-compressor-manual.pdf");
  });

  it("says why when the example cannot be fetched, and can be tried again", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => {
        throw new TypeError("Failed to fetch");
      }),
    );
    useStore.setState({ docs: [], docsLoaded: true, uploadError: null });
    render(<EmptyChat />);
    const button = screen.getByRole("button", {
      name: "Try the example manual",
    });
    fireEvent.click(button);
    await waitFor(() =>
      expect(useStore.getState().uploadError).toContain("Failed to fetch"),
    );
    await waitFor(() => expect(button).toBeEnabled());
  });

  it("offers ready questions once the example is indexed", () => {
    const ask = vi.fn(async () => {});
    const sample = {
      doc_id: "s",
      name: "dc20-compressor-manual.pdf",
      status: "ready",
    } as DocMeta;
    useStore.setState({ docs: [sample], docsLoaded: true, ask });
    render(<EmptyChat />);
    expect(
      screen.queryByRole("button", { name: "Try the example manual" }),
    ).not.toBeInTheDocument();
    const question = "What must I do before any service work?";
    fireEvent.click(screen.getByRole("button", { name: question }));
    expect(ask).toHaveBeenCalledWith(question);
  });
});

describe("Sidebar chat history", () => {
  const removeChat = vi.fn().mockResolvedValue(undefined);
  const openChat = vi.fn().mockResolvedValue(undefined);

  beforeEach(() => {
    removeChat.mockClear();
    openChat.mockClear();
    useStore.setState({
      chats: [
        { id: "a".repeat(32), title: "Air filter interval", updated_at: 2 },
        { id: "b".repeat(32), title: "מרווחי טיפול בדחסן", updated_at: 1 },
      ],
      activeId: "a".repeat(32),
      me: { auth: true, email: "owner@example.test" },
      removeChat,
      openChat,
    });
  });

  it("lists the chats and opens one on click", () => {
    render(<Sidebar />);
    fireEvent.click(screen.getByRole("button", { name: "מרווחי טיפול בדחסן" }));
    expect(openChat).toHaveBeenCalledWith("b".repeat(32));
    expect(
      screen.getByRole("button", { name: "Air filter interval" }),
    ).toHaveAttribute("aria-current", "true");
  });

  it("asks before deleting, and does nothing when cancelled", () => {
    render(<Sidebar />);
    fireEvent.click(
      screen.getByRole("button", { name: /Delete chat: Air filter interval/ }),
    );
    expect(screen.getByText("Delete this chat?")).toBeInTheDocument();
    expect(removeChat).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByText("Delete this chat?")).not.toBeInTheDocument();
    expect(removeChat).not.toHaveBeenCalled();
  });

  it("deletes only the confirmed chat", () => {
    render(<Sidebar />);
    fireEvent.click(
      screen.getByRole("button", { name: /Delete chat: Air filter interval/ }),
    );
    fireEvent.click(screen.getByRole("button", { name: /^Delete$/ }));
    expect(removeChat).toHaveBeenCalledExactlyOnceWith("a".repeat(32));
  });

  it("shows who is signed in, and hides the account row when there is no login", () => {
    const { unmount } = render(<Sidebar />);
    expect(screen.getByText("owner@example.test")).toBeInTheDocument();
    unmount();
    useStore.setState({ me: { auth: false } });
    render(<Sidebar />);
    expect(screen.queryByText("owner@example.test")).not.toBeInTheDocument();
  });
});
