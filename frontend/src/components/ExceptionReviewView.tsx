"use client";

import { useMemo, useState } from "react";
import OcrProductReview from "./OcrProductReview";

export type ReviewQueueItem = {
  documentId: string;
  filename: string;
  rowId?: string;
};

type PipelineSnapshot = {
  pipeline_id?: string;
  summary?: Record<string, unknown>;
  exceptions?: Array<Record<string, unknown>>;
  csv_skipped?: Array<Record<string, unknown>>;
  match_run_id?: string;
  receiving_run_id?: string;
  exceptions_synced_at?: string;
  match_linked?: boolean;
  linked_document_id?: string;
  linked_row_id?: string;
};

type Props = {
  apiBase: string;
  queue: ReviewQueueItem[];
  initialIndex?: number;
  orderId?: string | null;
  pipelineId?: string | null;
  matchRunId?: string | null;
  onBack: () => void;
  onQueueFinished?: () => void;
  onRowConfirmed?: (
    documentId: string,
    rowId: string,
    pipeline?: PipelineSnapshot | null,
  ) => void;
};

export default function ExceptionReviewView({
  apiBase,
  queue,
  initialIndex = 0,
  orderId,
  pipelineId,
  matchRunId,
  onBack,
  onQueueFinished,
  onRowConfirmed,
}: Props) {
  const [items, setItems] = useState<ReviewQueueItem[]>(() =>
    queue.length ? queue : [],
  );
  const [index, setIndex] = useState(() =>
    Math.min(Math.max(initialIndex, 0), Math.max((queue.length || 1) - 1, 0)),
  );
  const [done, setDone] = useState(false);
  const current = items[index];
  const progressLabel = useMemo(() => {
    const total = Math.max(items.length, 1);
    return `${Math.min(index + 1, total)} / ${total}`;
  }, [index, items.length]);

  function goPrev() {
    setIndex((value) => Math.max(0, value - 1));
  }

  function goNext() {
    setIndex((value) => Math.min(value + 1, Math.max(items.length - 1, 0)));
  }

  function advanceAfterConfirm(
    documentId: string,
    rowId: string,
    pipeline?: PipelineSnapshot | null,
  ) {
    onRowConfirmed?.(documentId, rowId, pipeline);
    setItems((prev) => {
      const next = prev.filter(
        (item) =>
          !(
            item.documentId === documentId &&
            (item.rowId || "") === (rowId || "")
          ),
      );
      if (!next.length) {
        setDone(true);
        onQueueFinished?.();
        return next;
      }
      setIndex((value) => Math.min(value, next.length - 1));
      return next;
    });
  }

  if (done || !items.length || !current?.documentId) {
    return (
      <section className="review-screen">
        <header className="wb-header">
          <button type="button" className="wb-link-btn" onClick={onBack}>
            ← 입고 작업대
          </button>
          <h1>예외 검수 완료</h1>
          <p>검수 대기 항목을 모두 처리했습니다.</p>
        </header>
        <div className="wb-card">
          <button type="button" className="wb-btn wb-btn-primary" onClick={onBack}>
            작업대로 돌아가기
          </button>
        </div>
      </section>
    );
  }

  return (
    <section className="review-screen" aria-label="예외 검수">
      <header className="wb-header">
        <div className="wb-crumb">
          <button type="button" className="wb-link-btn" onClick={onBack}>
            ← 입고 작업대
          </button>
          <span>예외 검수</span>
        </div>
        <div className="wb-header-row">
          <div>
            <h1>예외 검수</h1>
            <p>
              왼쪽 PDF 원본과 오른쪽 OCR·발주 후보를 대조한 뒤 확정 및 저장합니다. (
              {current.filename || current.documentId})
            </p>
          </div>
          <div className="review-progress" aria-live="polite">
            <span>진행 {progressLabel}</span>
            <div className="analysis-zoom-controls">
              <button type="button" className="analysis-zoom-btn" disabled={index <= 0} onClick={goPrev}>
                ← 이전
              </button>
              <button
                type="button"
                className="analysis-zoom-btn"
                disabled={index >= items.length - 1}
                onClick={goNext}
              >
                다음 →
              </button>
            </div>
          </div>
        </div>
      </header>
      <div className="review-screen-body">
        <OcrProductReview
          key={`${current.documentId}:${current.rowId || ""}:${index}`}
          apiBase={apiBase}
          documentId={current.documentId}
          filename={current.filename}
          pageNumber={1}
          zoom={70}
          initialRowId={current.rowId}
          orderId={orderId || null}
          pipelineId={pipelineId || null}
          matchRunId={matchRunId || null}
          onInitialPage={() => undefined}
          onRowConfirmed={(rowId, pipeline) =>
            advanceAfterConfirm(current.documentId, rowId, pipeline)
          }
          onDocumentReviewComplete={() => {
            setItems((prev) => {
              if (!prev.length) return prev;
              const next = prev.filter((item) => item.documentId !== current.documentId);
              if (!next.length) {
                setDone(true);
                onQueueFinished?.();
                return next;
              }
              setIndex((value) => Math.min(value, next.length - 1));
              return next;
            });
          }}
        />
      </div>
    </section>
  );
}
