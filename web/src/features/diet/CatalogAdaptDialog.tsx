import { useEffect, useRef, useState } from "react";
import { BookCopy, LoaderCircle, Search, X } from "lucide-react";
import { ErrorNotice, LoadingState } from "../../components/Common";
import { adaptCatalogRecipe, dietGet } from "./api";
import type { FoodHit, Page, PersonalRecipeInput } from "./types";

export function CatalogAdaptDialog({
  onClose,
  onAdapted,
}: {
  onClose: () => void;
  onAdapted: (input: PersonalRecipeInput) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [query, setQuery] = useState("炒");
  const [hits, setHits] = useState<FoodHit[]>([]);
  const [loading, setLoading] = useState(false);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);

  const search = async (term: string) => {
    const trimmed = term.trim();
    if (!trimmed) {
      setHits([]);
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const page = await dietGet<Page<FoodHit>>(
        `/foods?query=${encodeURIComponent(trimmed)}&food_kind=recipe&limit=20`,
      );
      setHits(page.items.filter((hit) => hit.food_ref.kind === "recipe"));
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "检索公共菜谱失败");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    const element = dialog.current;
    element?.showModal();
    void search("炒");
    return () => element?.close();
  }, []);

  const choose = async (hit: FoodHit) => {
    if (hit.food_ref.kind !== "recipe") return;
    setBusyId(hit.food_ref.id);
    setError(null);
    try {
      const input = await adaptCatalogRecipe(hit.food_ref.id);
      onAdapted(input);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "改编预填失败");
    } finally {
      setBusyId(null);
    }
  };

  return (
    <dialog
      ref={dialog}
      className="diet-dialog"
      aria-labelledby="catalog-adapt-title"
      onCancel={(event) => {
        if (busyId !== null) event.preventDefault();
        else onClose();
      }}
    >
      <div className="diet-dialog-heading">
        <h2 id="catalog-adapt-title">从公共菜谱改编</h2>
        <button
          type="button"
          className="icon-button"
          title="关闭改编选择"
          aria-label="关闭改编选择"
          disabled={busyId !== null}
          onClick={onClose}
        >
          <X size={18} />
        </button>
      </div>
      <p className="muted">
        复制公共菜谱结构并保留原来源与授权信息，保存后仅属于你的私人食谱库，不影响公共菜谱。
      </p>
      {error && <ErrorNotice message={error} />}
      <form
        className="diet-food-row"
        onSubmit={(event) => {
          event.preventDefault();
          void search(query);
        }}
      >
        <label className="field">
          <span>搜索公共菜谱</span>
          <input
            value={query}
            maxLength={120}
            required
            placeholder="例如：西红柿炒鸡蛋、南瓜"
            onChange={(event) => setQuery(event.target.value)}
          />
        </label>
        <button
          type="submit"
          className="button button-secondary"
          disabled={loading || busyId !== null}
        >
          <Search size={16} />
          搜索
        </button>
      </form>
      {loading ? (
        <LoadingState label="正在检索公共菜谱" />
      ) : hits.length ? (
        <div className="diet-food-results" role="list">
          {hits.map((hit) => {
            if (hit.food_ref.kind !== "recipe") return null;
            const recipeId = hit.food_ref.id;
            return (
              <button
                type="button"
                role="listitem"
                key={recipeId}
                disabled={busyId !== null}
                onClick={() => void choose(hit)}
              >
                <strong>
                  {busyId === recipeId ? <LoaderCircle size={15} className="spin" /> : <BookCopy size={15} />}{" "}
                  {hit.name}
                </strong>
                <small>公共菜谱 · 版本 {hit.food_ref.version} · 点击复制到私人食谱编辑器</small>
              </button>
            );
          })}
        </div>
      ) : (
        <p className="muted">没有找到匹配的公共菜谱，请换个关键词重试。</p>
      )}
      <div className="modal-actions">
        <button type="button" className="button button-secondary" disabled={busyId !== null} onClick={onClose}>
          取消
        </button>
      </div>
    </dialog>
  );
}
