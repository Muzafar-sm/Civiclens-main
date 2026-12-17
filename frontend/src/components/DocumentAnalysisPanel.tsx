'use client';

import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  analyzeDocument,
  formatTimestamp,
  getDocumentInsight,
  getLatestDocumentInsight,
  listDocumentInsights,
} from '@/lib/api';
import {
  analysisStatusBadgeClass,
  analysisStatusLabel,
  canAnalyseDocument,
  hasActiveProcessing,
  isLikelyNetworkError,
  messageForAnalysisError,
  resultFromInsight,
  whyCannotAnalyse,
} from '@/lib/analysis';
import type {
  AnalysisResultPayload,
  InsightDetail,
  InsightHistoryItem,
} from '@/types/analysis';
import { ApiError } from '@/types/documents';

interface DocumentAnalysisPanelProps {
  documentId: number;
  filename: string;
  documentStatus: string;
  hasExtractedText: boolean;
}

function AnalysisResultsView({ result }: { result: AnalysisResultPayload }) {
  return (
    <div className="space-y-8">
      <section>
        <h3 className="text-lg font-semibold text-gray-900 mb-2">
          Executive summary
        </h3>
        <div className="prose prose-sm max-w-none text-gray-800 whitespace-pre-wrap leading-relaxed">
          {result.executive_summary}
        </div>
      </section>

      {result.key_findings.length > 0 && (
        <section>
          <h3 className="text-lg font-semibold text-gray-900 mb-3">
            Key findings
          </h3>
          <ul className="space-y-5">
            {result.key_findings.map((finding, index) => (
              <li
                key={`${finding.title}-${index}`}
                className="border-l-2 border-gray-300 pl-4"
              >
                <h4 className="font-medium text-gray-900">{finding.title}</h4>
                <p className="mt-1 text-sm text-gray-700">{finding.description}</p>
                <blockquote className="mt-3 border border-gray-200 bg-gray-50 px-3 py-2 text-sm text-gray-800 italic">
                  <span className="not-italic block text-xs font-medium uppercase tracking-wide text-gray-500 mb-1">
                    Supporting quotation
                  </span>
                  “{finding.supporting_evidence}”
                </blockquote>
                {(finding.source_location || finding.confidence != null) && (
                  <p className="mt-2 text-xs text-gray-500">
                    {finding.source_location
                      ? `Source location: ${finding.source_location}`
                      : null}
                    {finding.source_location && finding.confidence != null
                      ? ' · '
                      : null}
                    {finding.confidence != null
                      ? `Model confidence: ${finding.confidence}`
                      : null}
                  </p>
                )}
              </li>
            ))}
          </ul>
        </section>
      )}

      {result.entities.length > 0 && (
        <section>
          <h3 className="text-lg font-semibold text-gray-900 mb-3">Entities</h3>
          <ul className="space-y-3">
            {result.entities.map((entity, index) => (
              <li key={`${entity.name}-${index}`} className="text-sm">
                <span className="font-medium text-gray-900">{entity.name}</span>
                <span className="text-gray-500"> · {entity.entity_type}</span>
                {entity.description ? (
                  <p className="text-gray-700 mt-0.5">{entity.description}</p>
                ) : null}
              </li>
            ))}
          </ul>
        </section>
      )}

      {result.important_dates_and_figures.length > 0 && (
        <section>
          <h3 className="text-lg font-semibold text-gray-900 mb-3">
            Dates and figures
          </h3>
          <ul className="space-y-4">
            {result.important_dates_and_figures.map((item, index) => (
              <li key={`${item.label}-${index}`} className="text-sm">
                <p className="font-medium text-gray-900">
                  {item.value}
                  <span className="font-normal text-gray-600"> — {item.label}</span>
                </p>
                <p className="text-gray-700 mt-0.5">{item.context}</p>
                <blockquote className="mt-2 border border-gray-200 bg-gray-50 px-3 py-2 text-gray-800 italic">
                  <span className="not-italic block text-xs font-medium uppercase tracking-wide text-gray-500 mb-1">
                    Supporting quotation
                  </span>
                  “{item.source_evidence}”
                </blockquote>
              </li>
            ))}
          </ul>
        </section>
      )}

      {result.topics.length > 0 && (
        <section>
          <h3 className="text-lg font-semibold text-gray-900 mb-3">Topics</h3>
          <ul className="flex flex-wrap gap-2">
            {result.topics.map((topic) => (
              <li
                key={topic}
                className="text-sm text-gray-800 border border-gray-200 px-2.5 py-1 rounded"
              >
                {topic}
              </li>
            ))}
          </ul>
        </section>
      )}

      {result.key_findings.length === 0 &&
        result.entities.length === 0 &&
        result.important_dates_and_figures.length === 0 &&
        result.topics.length === 0 && (
          <p className="text-sm text-gray-600">
            The executive summary is available, but no structured findings,
            entities, dates, or topics were returned for this analysis.
          </p>
        )}
    </div>
  );
}

export default function DocumentAnalysisPanel({
  documentId,
  filename,
  documentStatus,
  hasExtractedText,
}: DocumentAnalysisPanelProps) {
  const [history, setHistory] = useState<InsightHistoryItem[]>([]);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [selectedDetail, setSelectedDetail] = useState<InsightDetail | null>(
    null
  );
  const [historyLoading, setHistoryLoading] = useState(true);
  const [detailLoading, setDetailLoading] = useState(false);
  const [analyzing, setAnalyzing] = useState(false);
  const [panelError, setPanelError] = useState<string | null>(null);
  const [actionMessage, setActionMessage] = useState<string | null>(null);

  const refreshHistory = useCallback(async (): Promise<InsightHistoryItem[]> => {
    const response = await listDocumentInsights(documentId);
    setHistory(response.items);
    return response.items;
  }, [documentId]);

  const loadInitial = useCallback(async () => {
    setHistoryLoading(true);
    setPanelError(null);
    try {
      const items = await refreshHistory();
      const latest = await getLatestDocumentInsight(documentId);
      if (latest) {
        setSelectedId(latest.id);
        setSelectedDetail(latest);
      } else if (items.length > 0) {
        const first = items[0];
        setSelectedId(first.id);
        if (first.analysis_status === 'completed') {
          const detail = await getDocumentInsight(documentId, first.id);
          setSelectedDetail(detail);
        } else {
          setSelectedDetail({
            ...first,
            result_json: null,
          });
        }
      } else {
        setSelectedId(null);
        setSelectedDetail(null);
      }
    } catch (err) {
      setPanelError(
        err instanceof ApiError
          ? err.message
          : err instanceof Error
            ? err.message
            : 'Failed to load analysis history'
      );
    } finally {
      setHistoryLoading(false);
    }
  }, [documentId, refreshHistory]);

  useEffect(() => {
    void loadInitial();
  }, [loadInitial]);

  const eligible = canAnalyseDocument({
    documentStatus,
    hasExtractedText,
    history,
    requestInFlight: analyzing,
  });
  const blockedReason = whyCannotAnalyse({
    documentStatus,
    hasExtractedText,
    history,
    requestInFlight: analyzing,
  });
  const processingActive = hasActiveProcessing(history, analyzing);

  const displayedResult = useMemo(
    () => resultFromInsight(selectedDetail),
    [selectedDetail]
  );

  const selectHistoryItem = async (item: InsightHistoryItem) => {
    setSelectedId(item.id);
    setActionMessage(null);
    setPanelError(null);
    if (item.analysis_status !== 'completed') {
      setSelectedDetail({
        ...item,
        result_json: null,
      });
      return;
    }
    setDetailLoading(true);
    try {
      const detail = await getDocumentInsight(documentId, item.id);
      setSelectedDetail(detail);
    } catch (err) {
      setPanelError(messageForAnalysisError(err));
    } finally {
      setDetailLoading(false);
    }
  };

  const handleAnalyse = async () => {
    if (!eligible || analyzing) return;
    setAnalyzing(true);
    setPanelError(null);
    setActionMessage(
      `Analysing “${filename}”. This may take some time for longer documents.`
    );
    try {
      const detail = await analyzeDocument(documentId);
      await refreshHistory();
      setSelectedId(detail.id);
      setSelectedDetail(detail);
      setActionMessage('Analysis completed.');
    } catch (err) {
      const message = messageForAnalysisError(err);
      setPanelError(message);
      setActionMessage(null);
      try {
        const items = await refreshHistory();
        if (isLikelyNetworkError(err)) {
          setActionMessage(
            'Connection interrupted. History was refreshed from the server.'
          );
        }
        const processing = items.find(
          (item) => item.analysis_status === 'processing'
        );
        if (processing) {
          setSelectedId(processing.id);
          setSelectedDetail({ ...processing, result_json: null });
        } else {
          const failed =
            err instanceof ApiError &&
            err.detail &&
            typeof err.detail === 'object' &&
            'insight_id' in err.detail &&
            typeof (err.detail as { insight_id?: unknown }).insight_id ===
              'number'
              ? items.find(
                  (item) =>
                    item.id ===
                    (err.detail as { insight_id: number }).insight_id
                )
              : items.find((item) => item.analysis_status === 'failed');
          if (failed) {
            setSelectedId(failed.id);
            setSelectedDetail({ ...failed, result_json: null });
          }
        }
      } catch {
        // Keep the primary analysis error visible.
      }
    } finally {
      setAnalyzing(false);
    }
  };

  return (
    <section className="border-t border-gray-200 pt-6 space-y-6" aria-labelledby="analysis-heading">
      <div className="flex flex-col sm:flex-row sm:items-start sm:justify-between gap-4">
        <div>
          <h2 id="analysis-heading" className="text-xl font-semibold text-gray-900">
            Document analysis
          </h2>
          <p className="mt-1 text-sm text-gray-600">
            Run AI analysis explicitly. Upload and ingestion status are separate
            from analysis status.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void handleAnalyse()}
          disabled={!eligible}
          className="inline-flex items-center justify-center rounded-md bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700 disabled:opacity-50 disabled:cursor-not-allowed"
        >
          {analyzing
            ? 'Analysing…'
            : history.some((item) => item.analysis_status !== 'processing')
              ? 'Re-analyse document'
              : 'Analyse document'}
        </button>
      </div>

      {blockedReason && !analyzing && (
        <p className="text-sm text-gray-600">{blockedReason}</p>
      )}

      {(analyzing || processingActive) && (
        <div
          className="rounded-md border border-blue-200 bg-blue-50 px-4 py-3 text-sm text-blue-900"
          role="status"
          aria-live="polite"
        >
          <p className="font-medium">Analysis in progress</p>
          <p className="mt-1">
            Document: {filename}. Please wait — longer documents can take several
            minutes. Do not start another analysis until this one finishes.
          </p>
        </div>
      )}

      {actionMessage && !panelError && (
        <p className="text-sm text-gray-700" role="status">
          {actionMessage}
        </p>
      )}

      {panelError && (
        <div
          className="rounded-md border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800"
          role="alert"
        >
          {panelError}
        </div>
      )}

      <div>
        <h3 className="text-base font-semibold text-gray-900 mb-2">
          Analysis history
        </h3>
        {historyLoading ? (
          <p className="text-sm text-gray-600">Loading analysis history…</p>
        ) : history.length === 0 ? (
          <p className="text-sm text-gray-600">
            No AI analysis attempts yet for this document.
          </p>
        ) : (
          <ul className="divide-y divide-gray-200 border border-gray-200 rounded-md">
            {history.map((item) => {
              const selected = item.id === selectedId;
              return (
                <li key={item.id}>
                  <button
                    type="button"
                    onClick={() => void selectHistoryItem(item)}
                    className={`w-full text-left px-4 py-3 hover:bg-gray-50 ${
                      selected ? 'bg-gray-50' : ''
                    }`}
                  >
                    <div className="flex flex-wrap items-center gap-2 mb-1">
                      <span className="text-sm font-medium text-gray-900">
                        Analysis #{item.id}
                      </span>
                      <span
                        className={`inline-flex px-2 py-0.5 rounded-full text-xs font-medium ${analysisStatusBadgeClass(item.analysis_status)}`}
                      >
                        {analysisStatusLabel(item.analysis_status)}
                      </span>
                    </div>
                    <p className="text-xs text-gray-500">
                      {item.provider ?? '—'}
                      {item.model_name ? ` / ${item.model_name}` : ''}
                      {item.prompt_version ? ` · ${item.prompt_version}` : ''}
                    </p>
                    <p className="text-xs text-gray-500 mt-0.5">
                      Started {formatTimestamp(item.generated_at)}
                      {item.completed_at
                        ? ` · Completed ${formatTimestamp(item.completed_at)}`
                        : ''}
                    </p>
                    {item.analysis_status === 'failed' && item.error_message ? (
                      <p className="text-xs text-red-700 mt-1">
                        {item.error_message}
                      </p>
                    ) : null}
                  </button>
                </li>
              );
            })}
          </ul>
        )}
      </div>

      <div className="min-h-[6rem]">
        <h3 className="text-base font-semibold text-gray-900 mb-3">
          Selected analysis
        </h3>
        {detailLoading && (
          <p className="text-sm text-gray-600">Loading analysis…</p>
        )}
        {!detailLoading && !selectedDetail && (
          <p className="text-sm text-gray-600">
            Select an analysis from history, or run Analyse document.
          </p>
        )}
        {!detailLoading && selectedDetail?.analysis_status === 'processing' && (
          <p className="text-sm text-blue-800">
            This analysis is still processing. Refresh the page later or wait
            for the current request to finish.
          </p>
        )}
        {!detailLoading && selectedDetail?.analysis_status === 'failed' && (
          <div className="rounded-md border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800">
            <p className="font-medium">Analysis failed</p>
            <p className="mt-1">
              {selectedDetail.error_message ||
                'No additional error details were stored.'}
            </p>
          </div>
        )}
        {!detailLoading &&
          selectedDetail?.analysis_status === 'completed' &&
          displayedResult && (
            <AnalysisResultsView result={displayedResult} />
          )}
        {!detailLoading &&
          selectedDetail?.analysis_status === 'completed' &&
          !displayedResult && (
            <p className="text-sm text-amber-800">
              This analysis is marked completed, but the structured result could
              not be read.
              {selectedDetail.summary
                ? ` Summary: ${selectedDetail.summary}`
                : ''}
            </p>
          )}
      </div>
    </section>
  );
}
