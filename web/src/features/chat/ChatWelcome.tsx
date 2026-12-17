import { ArrowUpRight, Salad } from "lucide-react";
import { promptSuggestions } from "./chatUtils";

export function ChatWelcome({
  disabled,
  onSendPrompt,
  onFillPrompt,
}: {
  disabled: boolean;
  onSendPrompt: (prompt: string) => void;
  onFillPrompt: (prompt: string) => void;
}) {
  return (
    <div className="chat-welcome">
      <div className="welcome-mark">
        <Salad size={30} strokeWidth={1.6} />
      </div>
      <p className="welcome-eyebrow">好好吃饭的每一天</p>
      <h1>今天，想吃点什么？</h1>
      <div className="prompt-suggestions">
        {promptSuggestions.map((suggestion) => (
          <button
            key={suggestion.title}
            type="button"
            onClick={() => {
              if (disabled) {
                onFillPrompt(suggestion.prompt);
              } else {
                onSendPrompt(suggestion.prompt);
              }
            }}
          >
            <img src={suggestion.image} alt={suggestion.alt} width="720" height="440" />
            <span className="suggestion-copy">
              <small>{suggestion.detail}</small>
              <strong>{suggestion.title}</strong>
              <ArrowUpRight size={17} aria-hidden="true" />
            </span>
          </button>
        ))}
      </div>
      <p className="welcome-footnote">餐桌灵感 · 点击卡片直接提问，具体餐食以推荐结果为准</p>
    </div>
  );
}
