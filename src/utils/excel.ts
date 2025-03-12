import * as XLSX from 'xlsx';
import { ReturnItem, ProductInfo } from '@/types/returns';

export function parseReturnExcel(file: File): Promise<ReturnItem[]> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    
    reader.onload = (e) => {
      try {
        const data = new Uint8Array(e.target?.result as ArrayBuffer);
        const workbook = XLSX.read(data, { type: 'array' });
        const worksheet = workbook.Sheets[workbook.SheetNames[0]];
        const jsonData = XLSX.utils.sheet_to_json(worksheet) as Record<string, any>[];

        // 셀메이트 엑셀 형식인지 확인 (바코드번호, 입고수량 컬럼이 있는지)
        const isCellmateFormat = jsonData.length > 0 && 
          ('바코드번호' in jsonData[0] && '입고수량' in jsonData[0]);

        if (isCellmateFormat) {
          const returns: ReturnItem[] = jsonData.map((row: Record<string, any>) => ({
            customerName: '셀메이트 업로드',
            orderNumber: '-',
            productName: '',  // 바코드로 상품 매칭 시 업데이트됨
            optionName: '',   // 바코드로 상품 매칭 시 업데이트됨
            quantity: parseInt(row['입고수량']?.toString() || '0'),
            returnTrackingNumber: '',
            returnReason: '셀메이트 업로드',
            barcode: row['바코드번호']?.toString() || '',
            zigzagProductCode: '',
            status: 'PENDING' as const
          }));
          resolve(returns);
        } else {
          // 기존 스마트스토어/지그재그 엑셀 형식 처리
          const returns: ReturnItem[] = jsonData.map((row: Record<string, any>) => ({
            customerName: row['고객명']?.toString() || row['주문자명']?.toString() || row['구매자명']?.toString() || '',
            orderNumber: row['주문번호']?.toString() || row['주문 번호']?.toString() || row['주문정보']?.toString() || '',
            productName: row['상품명']?.toString() || row['제품명']?.toString() || row['품명']?.toString() || '',
            optionName: cleanOptionName(row['옵션명']?.toString() || row['옵션정보']?.toString() || row['옵션']?.toString() || ''),
            quantity: parseInt(row['수량']?.toString() || row['주문수량']?.toString() || row['반품수량']?.toString() || '0'),
            returnTrackingNumber: row['반품송장번호']?.toString() || row['송장번호']?.toString() || row['운송장번호']?.toString() || '',
            returnReason: row['반품사유']?.toString() || row['반품 사유']?.toString() || row['사유']?.toString() || '',
            barcode: row['바코드']?.toString() || row['상품코드']?.toString() || row['제품코드']?.toString() || '',
            zigzagProductCode: row['자체상품코드']?.toString() || row['상품코드']?.toString() || '',
            status: 'PENDING' as const
          }));
          resolve(returns);
        }
      } catch (error) {
        reject(error);
      }
    };

    reader.onerror = (error) => reject(error);
    reader.readAsArrayBuffer(file);
  });
}

export function parseProductExcel(file: File): Promise<ProductInfo[]> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    
    reader.onload = (e) => {
      try {
        const data = new Uint8Array(e.target?.result as ArrayBuffer);
        const workbook = XLSX.read(data, { type: 'array' });
        const worksheet = workbook.Sheets[workbook.SheetNames[0]];
        const jsonData = XLSX.utils.sheet_to_json(worksheet);

        const products: ProductInfo[] = jsonData.map((row: any) => ({
          barcode: row['바코드번호'] || row['바코드'] || '',
          productName: row['상품명(서식)'] || '',
          purchaseName: row['사입상품명'] || '',
          optionName: row['옵션명'] || '',
          zigzagProductCode: row['자체상품코드'] || row['상품코드'] || ''
        }));

        resolve(products);
      } catch (error) {
        reject(error);
      }
    };

    reader.onerror = (error) => reject(error);
    reader.readAsArrayBuffer(file);
  });
}

export function generateCellmateExcel(returns: ReturnItem[]) {
  const data = [
    ['바코드번호', '입고수량'],
    ...returns.map(item => [item.barcode, item.quantity])
  ];

  const worksheet = XLSX.utils.aoa_to_sheet(data);
  const workbook = XLSX.utils.book_new();
  XLSX.utils.book_append_sheet(workbook, worksheet, 'Sheet1');
  
  const excelBuffer = XLSX.write(workbook, { bookType: 'xlsx', type: 'array' });
  return new Blob([excelBuffer], { type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' });
}

function cleanOptionName(optionName: string): string {
  return optionName
    .replace(/색상:|색상선택:|사이즈 :|one size/gi, '')
    .trim();
}

export function downloadCellmateCSV(returns: ReturnItem[], date: string) {
  const blob = generateCellmateExcel(returns);
  const link = document.createElement('a');
  link.href = URL.createObjectURL(blob);
  
  // 날짜에서 숫자만 추출 (예: "2024. 3. 12." -> "0312")
  const dateNumbers = date.split('.').map(part => part.trim());
  const month = dateNumbers[1].padStart(2, '0');
  const day = dateNumbers[2].padStart(2, '0');
  const formattedDate = `${month}${day}`;
  
  link.download = `barcode${formattedDate}`;
  link.click();
  URL.revokeObjectURL(link.href);
} 