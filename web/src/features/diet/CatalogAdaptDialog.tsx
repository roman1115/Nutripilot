import { useEffect, useState } from "react";
import { BookCopy, LoaderCircle, Search } from "lucide-react";
import { ErrorNotice, LoadingState } from "../../components/Common";
import { Drawer, FormCard } from "../../components/ui";
import { adaptCatalogRecipe, dietGet } from "./api";
import type { FoodHit, Page, PersonalRecipeInput } from "./types";

export function CatalogAdaptDialog({
  onClose,
  onAdapted,
}: {
  onClose: () => void;
  onAdapted: (input: PersonalRecipeInput) => void;
}) {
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
    void search("炒");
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
    <Drawer
      title="从公共菜谱改编"
      subtitle="复制公共菜谱结构并保留原来源与授权信息，保存后仅属于你的私人食谱库。"
      icon={<BookCopy size={18} />}
      size="md"
      busy={busyId !== null}
      closeLabel="关闭改编选择"
      onClose={onClose}
      footerMeta={<span>找到 {hits.length} 道可改编菜谱</span>}
      footerActions={
        <button type="button" className="button button-secondary" disabled={busyId !== null} onClick={onClose}>
          取消
        </button>
      }
    >
      {error && <ErrorNotice message={error} />}

      <FormCard step={1} title="搜索公共菜谱" description="输入菜名关键字，选择后将复制到私人食谱编辑器继续调整。">
        <form
          className="diet-adapt-search-row"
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
      </FormCard>

      <FormCard step={2} title="匹配结果" description="点击任一道公共菜谱即可预填原料与做法。">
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
      </FormCard>
    </Drawer>
  );
}
