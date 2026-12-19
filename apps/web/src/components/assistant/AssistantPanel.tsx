"use client";

import { useRef, useState, type FormEvent } from "react";

import { Bot, FileText, Send, Sparkles } from "lucide-react";

import {
  askDocuments,
  type AskResponse,
} from "@/lib/documents";

type AssistantPanelProps = {
  organizationId: string;
  organizationName: string;
};

type ChatMessage = {
  id: number;
  role: "user" | "assistant";
  content: string;
  sources?: AskResponse["sources"];
  mode?: AskResponse["mode"];
  model?: string | null;
};

const SUGGESTIONS = [
  "What education is mentioned in my documents?",
  "Quelles expériences professionnelles sont mentionnées ?",
  "Find contact information in my documents",
  "Which skills are mentioned?",
];

export default function AssistantPanel({
  organizationId,
  organizationName,
}: AssistantPanelProps) {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [loading, setLoading] = useState(false);
  const nextId = useRef(1);

  async function sendQuestion(rawQuestion: string) {
    const question = rawQuestion.trim();

    if (!question || loading || !organizationId) {
      return;
    }

    const userMessage: ChatMessage = {
      id: nextId.current++,
      role: "user",
      content: question,
    };

    setMessages((current) => [...current, userMessage]);
    setInput("");
    setLoading(true);

    const result = await askDocuments(organizationId, question);

    setLoading(false);

    if (result.status === 200 && result.data) {
      setMessages((current) => [
        ...current,
        {
          id: nextId.current++,
          role: "assistant",
          content: result.data!.answer,
          sources: result.data!.sources,
          mode: result.data!.mode,
          model: result.data!.model,
        },
      ]);
    } else {
      setMessages((current) => [
        ...current,
        {
          id: nextId.current++,
          role: "assistant",
          content:
            "Unable to answer right now. Please try again in a moment.",
        },
      ]);
    }
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void sendQuestion(input);
  }

  return (
    <div className="panel assistant-panel">
      <div className="panel-header">
        <div>
          <h2>AI Assistant</h2>
          <p>
            Answers are grounded in the extracted text of{" "}
            {organizationName}, with cited sources.
          </p>
        </div>
        <Bot size={20} />
      </div>

      <div className="assistant-messages">
        {messages.length === 0 ? (
          <div className="assistant-empty">
            <Sparkles size={28} />
            <p>
              Ask a question about your documents. When no AI
              provider is configured, the assistant searches the
              extracted text directly and shows the matching
              passages.
            </p>
            <div className="assistant-suggestions">
              {SUGGESTIONS.map((suggestion) => (
                <button
                  key={suggestion}
                  type="button"
                  className="assistant-chip"
                  onClick={() => void sendQuestion(suggestion)}
                >
                  {suggestion}
                </button>
              ))}
            </div>
          </div>
        ) : (
          messages.map((message) =>
            message.role === "user" ? (
              <div
                key={message.id}
                className="assistant-message user"
              >
                {message.content}
              </div>
            ) : (
              <div
                key={message.id}
                className="assistant-message assistant"
              >
                <div className="assistant-answer">
                  {message.content}
                </div>

                {message.sources && message.sources.length > 0 ? (
                  <div className="assistant-sources">
                    {message.sources.map((source, index) => (
                      <div
                        className="assistant-source"
                        key={`${source.document_id}-${index}`}
                      >
                        <strong>
                          <FileText size={13} />{" "}
                          {source.filename}
                          {source.page ? ` — p. ${source.page}` : ""} ·{" "}
                          {Math.round(source.score * 100)}%
                        </strong>
                        <p>{source.excerpt}</p>
                      </div>
                    ))}
                  </div>
                ) : null}

                {message.mode ? (
                  <small className="assistant-mode">
                    {message.mode === "llm"
                      ? `AI answer · ${message.model ?? "model"}`
                      : message.mode === "refusal"
                        ? "Answer refused"
                        : "Extractive search over document text"}
                  </small>
                ) : null}
              </div>
            ),
          )
        )}

        {loading ? (
          <div className="assistant-message assistant">
            Searching your documents...
          </div>
        ) : null}
      </div>

      <form className="assistant-form" onSubmit={handleSubmit}>
        <input
          type="text"
          value={input}
          onChange={(event) => setInput(event.target.value)}
          placeholder="Ask a question about your documents..."
          aria-label="Ask a question about your documents"
          disabled={loading || !organizationId}
          maxLength={500}
        />
        <button
          type="submit"
          className="assistant-send"
          aria-label="Send question"
          disabled={loading || !input.trim() || !organizationId}
        >
          <Send size={17} />
        </button>
      </form>
    </div>
  );
}
