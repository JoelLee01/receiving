import { NextResponse } from 'next/server';
import fs from 'fs/promises';
import path from 'path';
import { ReturnItem, ReturnState } from '@/types/returns';

const DATA_FILE = path.join(process.cwd(), 'data', 'returns.json');
const BACKUP_DIR = path.join(process.cwd(), 'data', 'backups');
const MAX_BACKUPS = 5; // 최대 백업 파일 수

// 백업 파일 생성
async function createBackup() {
  try {
    await fs.mkdir(BACKUP_DIR, { recursive: true });
    const timestamp = new Date().toISOString().replace(/[:.]/g, '-');
    const backupFile = path.join(BACKUP_DIR, `returns-${timestamp}.json`);
    await fs.copyFile(DATA_FILE, backupFile);

    // 오래된 백업 파일 정리
    const backups = await fs.readdir(BACKUP_DIR);
    if (backups.length > MAX_BACKUPS) {
      const oldestBackup = backups.sort()[0];
      await fs.unlink(path.join(BACKUP_DIR, oldestBackup));
    }
  } catch (error) {
    console.error('Error creating backup:', error);
  }
}

// 데이터 파일이 없으면 생성
async function ensureDataFile() {
  try {
    await fs.mkdir(path.join(process.cwd(), 'data'), { recursive: true });
    try {
      await fs.access(DATA_FILE);
    } catch {
      const initialData = {
        pendingReturns: [],
        completedReturns: [],
        products: []
      };
      await fs.writeFile(DATA_FILE, JSON.stringify(initialData, null, 2));
      await createBackup(); // 초기 데이터의 백업 생성
    }
  } catch (error) {
    console.error('Error ensuring data file:', error);
    throw new Error('Failed to ensure data file');
  }
}

// 데이터 읽기
async function readData(): Promise<ReturnState> {
  try {
    await ensureDataFile();
    const data = await fs.readFile(DATA_FILE, 'utf-8');
    return JSON.parse(data);
  } catch (error) {
    console.error('Error reading data:', error);
    // 백업에서 복구 시도
    const backups = await fs.readdir(BACKUP_DIR);
    if (backups.length > 0) {
      const latestBackup = backups.sort().reverse()[0];
      const backupData = await fs.readFile(path.join(BACKUP_DIR, latestBackup), 'utf-8');
      await fs.writeFile(DATA_FILE, backupData); // 백업에서 복구
      return JSON.parse(backupData);
    }
    throw new Error('Failed to read data');
  }
}

// 데이터 쓰기
async function writeData(data: ReturnState) {
  try {
    await ensureDataFile();
    // 임시 파일에 먼저 쓰기
    const tempFile = `${DATA_FILE}.temp`;
    await fs.writeFile(tempFile, JSON.stringify(data, null, 2));
    // 성공하면 실제 파일로 이동
    await fs.rename(tempFile, DATA_FILE);
    // 백업 생성
    await createBackup();
  } catch (error) {
    console.error('Error writing data:', error);
    throw new Error('Failed to write data');
  }
}

export async function GET() {
  try {
    const data = await readData();
    return NextResponse.json(data);
  } catch (error) {
    console.error('GET request error:', error);
    return NextResponse.json({ error: 'Failed to read data' }, { status: 500 });
  }
}

export async function POST(request: Request) {
  try {
    const body = await request.json();
    const { action, data } = body;

    const currentData = await readData();

    switch (action) {
      case 'UPDATE_RETURNS':
        currentData.pendingReturns = data.pendingReturns;
        currentData.completedReturns = data.completedReturns;
        break;
      case 'UPDATE_PRODUCTS':
        currentData.products = data.products;
        break;
      case 'COMPLETE_RETURN':
        const { trackingNumber } = data;
        const now = new Date();
        
        const itemsToComplete = currentData.pendingReturns.filter(
          item => item.returnTrackingNumber === trackingNumber
        );

        currentData.pendingReturns = currentData.pendingReturns.filter(
          item => item.returnTrackingNumber !== trackingNumber
        );

        currentData.completedReturns = [
          ...currentData.completedReturns,
          ...itemsToComplete.map(item => ({
            ...item,
            status: 'COMPLETED' as const,
            completedAt: now
          }))
        ];
        break;
      default:
        throw new Error('Invalid action');
    }

    await writeData(currentData);
    return NextResponse.json({ success: true });
  } catch (error) {
    console.error('POST request error:', error);
    return NextResponse.json({ 
      error: 'Failed to update data',
      details: error instanceof Error ? error.message : 'Unknown error'
    }, { status: 500 });
  }
} 