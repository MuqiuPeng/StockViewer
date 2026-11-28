-- CreateTable
CREATE TABLE "FxDriver" (
    "series" TEXT NOT NULL,
    "date" DATE NOT NULL,
    "value" DECIMAL(18,6) NOT NULL,
    "source" TEXT NOT NULL,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT "FxDriver_pkey" PRIMARY KEY ("series","date")
);

-- CreateTable
CREATE TABLE "FxEvent" (
    "source" TEXT NOT NULL,
    "country" TEXT NOT NULL,
    "title" TEXT NOT NULL,
    "at" TIMESTAMPTZ(3) NOT NULL,
    "impact" TEXT NOT NULL,
    "forecast" TEXT,
    "previous" TEXT,
    "fetchedAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT "FxEvent_pkey" PRIMARY KEY ("source","country","title","at")
);

-- CreateTable
CREATE TABLE "FxHeadline" (
    "url" TEXT NOT NULL,
    "source" TEXT NOT NULL,
    "title" TEXT NOT NULL,
    "publishedAt" TIMESTAMPTZ(3) NOT NULL,
    "summary" TEXT,
    "fetchedAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT "FxHeadline_pkey" PRIMARY KEY ("url")
);

-- CreateTable
CREATE TABLE "FxReport" (
    "pair" TEXT NOT NULL,
    "weekStart" DATE NOT NULL,
    "title" TEXT NOT NULL,
    "body" TEXT NOT NULL,
    "author" TEXT NOT NULL,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT "FxReport_pkey" PRIMARY KEY ("pair","weekStart")
);

-- CreateIndex
CREATE INDEX "FxEvent_at_idx" ON "FxEvent"("at");

-- CreateIndex
CREATE INDEX "FxHeadline_publishedAt_idx" ON "FxHeadline"("publishedAt");
