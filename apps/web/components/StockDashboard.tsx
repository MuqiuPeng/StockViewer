'use client';

import { useState, useEffect, useMemo } from 'react';
import ChartPanel from './ChartPanel';
import IndicatorSelector from './IndicatorSelector';
import AddDatasetModal from './AddDatasetModal';
import IndicatorManager from './IndicatorManager';
import DataPanel from './DataPanel';
import StrategyManager from './StrategyManager';
import RunBacktestModal from './RunBacktestModal';
import BacktestPanel from './BacktestPanel';

interface DatasetInfo {
  name: string;
  code: string;
  filename: string;
  columns: string[];
  indicators: string[];
  rowCount: number;
  dataSource?: string;
}

interface CandleData {
  time: string; // YYYY-MM-DD format
  open: number;
  high: number;
  low: number;
  close: number;
}

interface IndicatorData {
  time: string; // YYYY-MM-DD format
  value: number | null;
}

interface DatasetData {
  meta: {
    name: string;
    filename: string;
    columns: string[];
    indicators: string[];
    rowCount: number;
    lastUpdate?: string;
  };
  candles: CandleData[];
  indicators: Record<string, IndicatorData[]>;
}

export default function StockDashboard() {
  const [datasets, setDatasets] = useState<DatasetInfo[]>([]);
  const [selectedDataset, setSelectedDataset] = useState<string>('');
  const [datasetData, setDatasetData] = useState<DatasetData | null>(null);
  const [enabledIndicators1, setEnabledIndicators1] = useState<Set<string>>(new Set());
  const [enabledIndicators2, setEnabledIndicators2] = useState<Set<string>>(new Set());
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [isAddDatasetModalOpen, setIsAddDatasetModalOpen] = useState(false);
  const [isIndicatorManagerOpen, setIsIndicatorManagerOpen] = useState(false);
  const [isOutdated, setIsOutdated] = useState(false);
  const [lastDataDate, setLastDataDate] = useState<string | null>(null);
  const [isUpdating, setIsUpdating] = useState(false);
  const [updateNotice, setUpdateNotice] = useState<string | null>(null);
  const [definedIndicators, setDefinedIndicators] = useState<string[]>([]);
  const [indicatorGroups, setIndicatorGroups] = useState<Set<string>>(new Set());
  const [crosshairTime, setCrosshairTime] = useState<string | null>(null);
  const [isStrategyManagerOpen, setIsStrategyManagerOpen] = useState(false);
  const [isRunBacktestOpen, setIsRunBacktestOpen] = useState(false);
  const [strategies, setStrategies] = useState<any[]>([]);
  const [isBacktestLoading, setIsBacktestLoading] = useState(false);
  const [backtestResults, setBacktestResults] = useState<any>(null);
  const [isBacktestPanelOpen, setIsBacktestPanelOpen] = useState(false);

  // Base indicators from API (not custom calculated)
  const BASE_INDICATORS = ['volume', 'turnover', 'amplitude', 'change_pct', 'change_amount', 'turnover_rate'];

  // Color palette matching ChartPanel
  const INDICATOR_COLORS = [
    '#2196F3', '#FF9800', '#4CAF50', '#9C27B0', '#F44336',
    '#00BCD4', '#FFEB3B', '#795548', '#607D8B', '#E91E63',
  ];

  // Calculate shared color map for all indicators across both charts
  const indicatorColorMap = useMemo(() => {
    const allEnabled = new Set([...enabledIndicators1, ...enabledIndicators2]);
    const sorted = Array.from(allEnabled).sort();
    const colorMap = new Map<string, string>();
    sorted.forEach((ind, idx) => {
      colorMap.set(ind, INDICATOR_COLORS[idx % INDICATOR_COLORS.length]);
    });
    return colorMap;
  }, [enabledIndicators1, enabledIndicators2]);

  // Load datasets list and defined indicators on mount
  useEffect(() => {
    // Load datasets
    fetch('/api/datasets')
      .then((res) => res.json())
      .then((data) => {
        if (data.error) {
          setError(data.message || 'Failed to load datasets');
          return;
        }
        const datasets = data.datasets || [];
        setDatasets(datasets);
        if (datasets.length > 0) {
          setSelectedDataset(datasets[0].name);
        }
      })
      .catch((err) => {
        setError(`Failed to load datasets: ${err.message}`);
      });

    // Load defined indicators
    fetch('/api/indicators')
      .then((res) => res.json())
      .then((data) => {
        if (data.indicators) {
          const outputColumns = data.indicators.map((ind: any) => ind.outputColumn);
          setDefinedIndicators(outputColumns);

          // Track which indicators are groups
          const groups = new Set<string>();
          data.indicators.forEach((ind: any) => {
            if (ind.isGroup && ind.groupName) {
              groups.add(ind.groupName);
            }
          });
          setIndicatorGroups(groups);
        }
      })
      .catch((err) => {
        console.error('Failed to load indicators:', err);
      });

    // Load strategies
    fetch('/api/strategies')
      .then((res) => res.json())
      .then((data) => {
        if (data.strategies) {
          setStrategies(data.strategies);
        }
      })
      .catch((err) => {
        console.error('Failed to load strategies:', err);
      });
  }, []);

  // Load dataset data when selection changes
  useEffect(() => {
    if (!selectedDataset) return;

    const loadDatasetData = async () => {
      setLoading(true);
      setError(null);
      setIsOutdated(false);
      setLastDataDate(null);

      try {
        const res = await fetch(`/api/dataset/${encodeURIComponent(selectedDataset)}`);
        const data = await res.json();

        if (data.error) {
          setError(data.message || 'Failed to load dataset');
          setDatasetData(null);
          return;
        }

        setDatasetData(data);

        // Check which currently enabled indicators are missing in the new dataset
        const availableIndicators = new Set(data.meta.indicators || []);
        const missingIndicators1 = Array.from(enabledIndicators1).filter(ind => !availableIndicators.has(ind));
        const missingIndicators2 = Array.from(enabledIndicators2).filter(ind => !availableIndicators.has(ind));
        const allMissingIndicators = [...new Set([...missingIndicators1, ...missingIndicators2])];

        // If there are missing indicators, calculate them automatically
        if (allMissingIndicators.length > 0) {
          console.log(`Auto-calculating ${allMissingIndicators.length} missing indicators for ${selectedDataset}...`);

          try {
            const indicatorsRes = await fetch('/api/indicators');
            const indicatorsData = await indicatorsRes.json();
            const allIndicators = indicatorsData.indicators || [];

            // Find the indicator definitions for missing indicators
            const indicatorsToApply = allIndicators.filter((ind: any) =>
              allMissingIndicators.includes(ind.outputColumn)
            );

            if (indicatorsToApply.length > 0) {
              // Apply each missing indicator
              for (const indicator of indicatorsToApply) {
                await fetch('/api/apply-indicator', {
                  method: 'POST',
                  headers: { 'Content-Type': 'application/json' },
                  body: JSON.stringify({
                    indicatorId: indicator.id,
                    stockIds: [selectedDataset],
                  }),
                });
                console.log(`Applied ${indicator.name} to ${selectedDataset}`);
              }

              // Reload the dataset to get the newly calculated indicators
              const reloadRes = await fetch(`/api/dataset/${encodeURIComponent(selectedDataset)}`);
              const reloadData = await reloadRes.json();
              if (!reloadData.error) {
                setDatasetData(reloadData);
              }
            }
          } catch (err) {
            console.error('Failed to auto-calculate missing indicators:', err);
            // Continue anyway - don't block loading
          }
        }

        // Keep existing enabled indicators if they exist in new dataset
        // No default indicators - user must manually enable them

        // Check if data is outdated based on lastUpdate time (older than 1 day)
        if (data.meta.lastUpdate) {
          const lastUpdateDate = new Date(data.meta.lastUpdate);
          const now = new Date();
          const daysDiff = (now.getTime() - lastUpdateDate.getTime()) / (1000 * 60 * 60 * 24);

          if (daysDiff > 1) {
            setIsOutdated(true);
            setLastDataDate(lastUpdateDate.toLocaleDateString());
          }
        }
      } catch (err: any) {
        setError(`Failed to load dataset: ${err.message}`);
        setDatasetData(null);
      } finally {
        setLoading(false);
      }
    };

    loadDatasetData();
  }, [selectedDataset]);

  // Helper function to check if an indicator column should be shown
  const isDefinedIndicator = (indicatorName: string): boolean => {
    // Check if it's a base indicator
    if (BASE_INDICATORS.includes(indicatorName)) {
      return true;
    }

    // Check if it's a single indicator
    if (definedIndicators.includes(indicatorName)) {
      return true;
    }

    // Check if it's a group indicator column (groupName:indicatorName)
    if (indicatorName.includes(':')) {
      const groupName = indicatorName.split(':')[0];
      if (indicatorGroups.has(groupName)) {
        return true;
      }
    }

    return false;
  };

  const handleToggleIndicator1 = (indicator: string) => {
    setEnabledIndicators1((prev) => {
      const next = new Set(prev);
      if (next.has(indicator)) {
        next.delete(indicator);
      } else {
        next.add(indicator);
      }
      return next;
    });
  };

  const handleToggleIndicator2 = (indicator: string) => {
    setEnabledIndicators2((prev) => {
      const next = new Set(prev);
      if (next.has(indicator)) {
        next.delete(indicator);
      } else {
        next.add(indicator);
      }
      return next;
    });
  };

  const refreshDatasets = async () => {
    try {
      const res = await fetch('/api/datasets');
      const data = await res.json();
      if (!data.error && data.datasets) {
        setDatasets(data.datasets);
      }
    } catch (err) {
      console.error('Failed to refresh datasets:', err);
    }
  };

  const handleAddDatasetSuccess = async (datasetName: string) => {
    setIsAddDatasetModalOpen(false);
    await refreshDatasets();
    setSelectedDataset(datasetName);
  };

  // 'incremental' appends bars after the last stored day. 'full' re-imports
  // the whole history from the dataset's data service — the only way to pick
  // up older history the service did not have when the dataset was created,
  // since incremental updates never look backwards.
  const handleUpdateData = async (mode: 'incremental' | 'full' = 'incremental') => {
    if (!selectedDataset) return;

    // The select holds the display name; the API wants symbol + data source.
    const ds = datasets.find((d) => d.name === selectedDataset);
    if (!ds) {
      setError(`Dataset "${selectedDataset}" is not in the list; reload the page.`);
      return;
    }
    if (
      mode === 'full' &&
      !window.confirm(
        `Re-import the full history of ${ds.name} (${ds.code})?\n\n` +
          'Stored prices are replaced from its data service and indicators are recomputed.'
      )
    ) {
      return;
    }

    setIsUpdating(true);
    setError(null);
    setUpdateNotice(null);

    try {
      const response = await fetch('/api/add-dataset', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          symbol: ds.code,
          dataSource: ds.dataSource || 'cn.stock',
          forceUpdate: true,
          fullRefresh: mode === 'full',
        }),
      });

      const data = await response.json();

      if (!response.ok || data.error) {
        setError(data.message || 'Failed to update stock data');
        return;
      }

      setUpdateNotice(
        data.servedBy ? `${data.message} (via ${data.servedBy})` : data.message || 'Updated'
      );

      // Refresh the dataset
      await refreshDatasets();

      // Reload the current dataset to show updated data
      await reloadCurrentDataset();
    } catch (err: any) {
      setError(`Failed to update stock data: ${err.message}`);
    } finally {
      setIsUpdating(false);
    }
  };

  const reloadCurrentDataset = async () => {
    if (!selectedDataset) return;

    try {
      const res = await fetch(`/api/dataset/${encodeURIComponent(selectedDataset)}`);
      const updatedData = await res.json();

      if (!updatedData.error) {
        setDatasetData(updatedData);
        setIsOutdated(false);
        setLastDataDate(null);
      }

      // Also reload defined indicators list
      const indicatorsRes = await fetch('/api/indicators');
      const indicatorsData = await indicatorsRes.json();
      if (indicatorsData.indicators) {
        const outputColumns = indicatorsData.indicators.map((ind: any) => ind.outputColumn);
        setDefinedIndicators(outputColumns);

        // Track which indicators are groups
        const groups = new Set<string>();
        indicatorsData.indicators.forEach((ind: any) => {
          if (ind.isGroup && ind.groupName) {
            groups.add(ind.groupName);
          }
        });
        setIndicatorGroups(groups);
      }
    } catch (err: any) {
      console.error('Failed to reload dataset:', err);
    }
  };

  return (
    <div className="stock-dashboard p-4">
      {error && (
        <div className="mb-4 p-3 bg-red-100 border border-red-400 text-red-700 rounded">
          {error}
        </div>
      )}

      <div className="mb-4 flex items-center gap-2">
        <label htmlFor="dataset-select" className="text-sm font-medium whitespace-nowrap">
          Select Dataset:
        </label>
        <select
          id="dataset-select"
          value={selectedDataset}
          onChange={(e) => setSelectedDataset(e.target.value)}
          className="flex-1 px-3 py-2 border border-gray-300 rounded"
          disabled={loading || datasets.length === 0}
        >
          {datasets.length === 0 ? (
            <option value="">No datasets available</option>
          ) : (() => {
            // Group datasets by data source
            const grouped = datasets.reduce((acc, ds) => {
              const source = ds.dataSource || 'cn.stock';
              if (!acc[source]) acc[source] = [];
              acc[source].push(ds);
              return acc;
            }, {} as Record<string, typeof datasets>);

            // Sort data sources
            const sources = Object.keys(grouped).sort();
            
            const options: JSX.Element[] = [];
            sources.forEach(source => {
              const sourceDatasets = grouped[source].sort((a, b) => a.name.localeCompare(b.name));
              options.push(
                <optgroup key={source} label={source}>
                  {sourceDatasets.map((ds) => (
                    <option key={ds.name} value={ds.name}>
                      {ds.name} ({ds.rowCount} rows)
                    </option>
                  ))}
                </optgroup>
              );
            });
            return options;
          })()}
        </select>
        <button
          onClick={() => handleUpdateData('incremental')}
          disabled={!selectedDataset || isUpdating}
          title="Fetch the latest bars for this dataset now"
          className="px-4 py-2 bg-blue-600 text-white rounded hover:bg-blue-700 focus:outline-none focus:ring-2 focus:ring-blue-500 whitespace-nowrap disabled:opacity-50 disabled:cursor-not-allowed"
        >
          {isUpdating ? 'Updating...' : '⟳ Update'}
        </button>
        <button
          onClick={() => handleUpdateData('full')}
          disabled={!selectedDataset || isUpdating}
          title="Re-import the full price history of this dataset from its data service"
          className="px-4 py-2 bg-gray-600 text-white rounded hover:bg-gray-700 focus:outline-none focus:ring-2 focus:ring-gray-500 whitespace-nowrap disabled:opacity-50 disabled:cursor-not-allowed"
        >
          {isUpdating ? 'Updating...' : 'Re-import History'}
        </button>
        <button
          onClick={() => setIsAddDatasetModalOpen(true)}
          className="px-4 py-2 bg-green-600 text-white rounded hover:bg-green-700 focus:outline-none focus:ring-2 focus:ring-green-500 whitespace-nowrap"
        >
          + Add Dataset
        </button>
        <button
          onClick={() => setIsIndicatorManagerOpen(true)}
          className="px-4 py-2 bg-purple-600 text-white rounded hover:bg-purple-700 focus:outline-none focus:ring-2 focus:ring-purple-500 whitespace-nowrap"
        >
          Manage Indicators
        </button>
        <button
          onClick={() => setIsStrategyManagerOpen(true)}
          className="px-4 py-2 bg-indigo-600 text-white rounded hover:bg-indigo-700 focus:outline-none focus:ring-2 focus:ring-indigo-500 whitespace-nowrap"
        >
          Manage Strategies
        </button>
        <button
          onClick={() => setIsRunBacktestOpen(true)}
          className="px-4 py-2 bg-orange-600 text-white rounded hover:bg-orange-700 focus:outline-none focus:ring-2 focus:ring-orange-500 whitespace-nowrap"
          disabled={!selectedDataset || strategies.length === 0}
        >
          Run Backtest
        </button>
      </div>

      {loading && (
        <div className="mb-4 text-gray-600">Loading dataset...</div>
      )}

      {updateNotice && (
        <div className="mb-4 p-3 bg-green-100 border border-green-400 text-green-800 rounded text-sm">
          {updateNotice}
        </div>
      )}

      {isOutdated && lastDataDate && (
        <div className="mb-4 p-3 bg-yellow-100 border border-yellow-400 text-yellow-800 rounded flex items-center justify-between">
          <span className="text-sm">
            ⚠️ Data is outdated. Last update: {lastDataDate}
          </span>
          <button
            onClick={() => handleUpdateData('incremental')}
            disabled={isUpdating}
            className="px-4 py-1 bg-yellow-600 text-white rounded hover:bg-yellow-700 focus:outline-none focus:ring-2 focus:ring-yellow-500 disabled:opacity-50 disabled:cursor-not-allowed text-sm"
          >
            {isUpdating ? 'Updating...' : 'Update Now'}
          </button>
        </div>
      )}

      {datasetData && (
        <div className="grid grid-cols-1 lg:grid-cols-4 gap-4">
          <div className="lg:col-span-1 flex flex-col space-y-4 min-h-0">
            <IndicatorSelector
              indicators={datasetData.meta.indicators.filter((ind: string) =>
                isDefinedIndicator(ind)
              )}
              enabledIndicators={enabledIndicators1}
              onToggle={handleToggleIndicator1}
              title="Indicator Chart 1"
              defaultCollapsed={true}
              colorMap={indicatorColorMap}
            />
            <IndicatorSelector
              indicators={datasetData.meta.indicators.filter((ind: string) =>
                isDefinedIndicator(ind)
              )}
              enabledIndicators={enabledIndicators2}
              onToggle={handleToggleIndicator2}
              title="Indicator Chart 2"
              defaultCollapsed={true}
              colorMap={indicatorColorMap}
            />
            <div className="flex-1 min-h-0">
              <DataPanel
                candles={datasetData.candles}
                indicators={datasetData.indicators}
                crosshairTime={crosshairTime}
                colorMap={indicatorColorMap}
                enabledIndicators1={enabledIndicators1}
                enabledIndicators2={enabledIndicators2}
                baseIndicators={BASE_INDICATORS}
                definedIndicators={definedIndicators}
                indicatorGroups={indicatorGroups}
              />
            </div>
          </div>
          <div className="lg:col-span-3">
            <ChartPanel
              candles={datasetData.candles}
              indicators={datasetData.indicators}
              enabledIndicators1={enabledIndicators1}
              enabledIndicators2={enabledIndicators2}
              colorMap={indicatorColorMap}
              onCrosshairMove={setCrosshairTime}
            />
          </div>
        </div>
      )}

      <AddDatasetModal
        isOpen={isAddDatasetModalOpen}
        onClose={() => setIsAddDatasetModalOpen(false)}
        onSuccess={handleAddDatasetSuccess}
      />

      <IndicatorManager
        isOpen={isIndicatorManagerOpen}
        onClose={() => setIsIndicatorManagerOpen(false)}
      />

      <StrategyManager
        isOpen={isStrategyManagerOpen}
        onClose={() => {
          setIsStrategyManagerOpen(false);
          // Reload strategies
          fetch('/api/strategies')
            .then((res) => res.json())
            .then((data) => {
              if (data.strategies) {
                setStrategies(data.strategies);
              }
            })
            .catch((err) => {
              console.error('Failed to reload strategies:', err);
            });
        }}
      />

      <RunBacktestModal
        isOpen={isRunBacktestOpen}
        onClose={() => setIsRunBacktestOpen(false)}
        onRun={async (strategyId, target, initialCash, commission, parameters, startDate, endDate) => {
          setIsBacktestLoading(true);
          setIsRunBacktestOpen(false);
          try {
            const response = await fetch('/api/backtest', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({
                strategyId,
                target,
                parameters: {
                  initialCash,
                  commission,
                  startDate,
                  endDate,
                  strategyParameters: parameters,
                },
              }),
            });

            const data = await response.json();
            if (data.error) {
              alert(`Backtest failed: ${data.message}`);
              return;
            }

            setBacktestResults(data.result);
            setIsBacktestPanelOpen(true);
          } catch (err) {
            alert(`Failed to run backtest: ${err instanceof Error ? err.message : 'Unknown error'}`);
          } finally {
            setIsBacktestLoading(false);
          }
        }}
        currentDataset={selectedDataset}
        strategies={strategies}
        isLoading={isBacktestLoading}
      />

      {backtestResults && datasetData && (
        <BacktestPanel
          metrics={backtestResults.metrics}
          equityCurve={backtestResults.equityCurve}
          tradeMarkers={backtestResults.tradeMarkers}
          candles={datasetData.candles}
          isOpen={isBacktestPanelOpen}
          onClose={() => setIsBacktestPanelOpen(false)}
        />
      )}
    </div>
  );
}

