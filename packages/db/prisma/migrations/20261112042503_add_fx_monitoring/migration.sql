-- CreateTable
CREATE TABLE "FxFixing" (
    "pair" TEXT NOT NULL,
    "source" TEXT NOT NULL,
    "date" DATE NOT NULL,
    "rate" DECIMAL(18,6) NOT NULL,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT "FxFixing_pkey" PRIMARY KEY ("pair","source","date")
);

-- CreateTable
CREATE TABLE "FxBankQuote" (
    "bank" TEXT NOT NULL,
    "currency" TEXT NOT NULL,
    "quotedAt" TIMESTAMPTZ(3) NOT NULL,
    "spotBuy" DECIMAL(18,6),
    "cashBuy" DECIMAL(18,6),
    "spotSell" DECIMAL(18,6),
    "cashSell" DECIMAL(18,6),
    "middle" DECIMAL(18,6),
    "fetchedAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT "FxBankQuote_pkey" PRIMARY KEY ("bank","currency","quotedAt")
);

-- CreateTable
CREATE TABLE "FxAlert" (
    "pair" TEXT NOT NULL,
    "date" DATE NOT NULL,
    "kind" TEXT NOT NULL,
    "message" TEXT NOT NULL,
    "value" DECIMAL(18,6),
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT "FxAlert_pkey" PRIMARY KEY ("pair","date","kind")
);

-- CreateTable
CREATE TABLE "FxPlan" (
    "id" TEXT NOT NULL,
    "userId" TEXT NOT NULL,
    "pair" TEXT NOT NULL DEFAULT 'AUD/CNY',
    "direction" TEXT NOT NULL DEFAULT 'buy_base',
    "totalAmount" DECIMAL(18,2) NOT NULL,
    "startDate" DATE NOT NULL,
    "months" INTEGER NOT NULL,
    "lowPct" INTEGER NOT NULL DEFAULT 20,
    "highPct" INTEGER NOT NULL DEFAULT 80,
    "favourableMult" DECIMAL(6,2) NOT NULL DEFAULT 2,
    "adverseMult" DECIMAL(6,2) NOT NULL DEFAULT 0.5,
    "notes" TEXT,
    "createdAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updatedAt" TIMESTAMP(3) NOT NULL,

    CONSTRAINT "FxPlan_pkey" PRIMARY KEY ("id")
);

-- CreateIndex
CREATE INDEX "FxAlert_pair_createdAt_idx" ON "FxAlert"("pair", "createdAt");

-- CreateIndex
CREATE UNIQUE INDEX "FxPlan_userId_key" ON "FxPlan"("userId");

-- AddForeignKey
ALTER TABLE "FxPlan" ADD CONSTRAINT "FxPlan_userId_fkey" FOREIGN KEY ("userId") REFERENCES "User"("id") ON DELETE CASCADE ON UPDATE CASCADE;
