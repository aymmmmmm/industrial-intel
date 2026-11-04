import { test, expect } from '@playwright/test';
import { readFileSync, mkdirSync } from 'node:fs';
import { resolve } from 'node:path';

test('已部署的新来源、通知、周期记录与原文版本对照可用', async ({page})=>{
 const credential=JSON.parse(readFileSync(resolve('../data/local-admin-credentials.json'),'utf8'));
 const out=resolve('../artifacts/batch-five-20261104/browser');mkdirSync(out,{recursive:true});
 const errors:string[]=[];page.on('pageerror',e=>errors.push(e.message));
 await page.goto('/');await page.getByLabel('账号',{exact:true}).fill(credential.username);await page.getByLabel('密码',{exact:true}).fill(credential.password);await page.getByRole('button',{name:'登录',exact:true}).click();
 await page.getByRole('button',{name:/新来源发现/}).click();await expect(page.getByRole('heading',{name:'新来源发现',exact:true})).toBeVisible();await expect(page.getByText('Bing 新闻搜索',{exact:true})).toHaveCount(1);await page.screenshot({path:out+'/discovery.png',fullPage:true});
 await page.getByRole('button',{name:/通知发送/}).click();await expect(page.getByRole('heading',{name:'通知发送',exact:true})).toBeVisible();await expect(page.getByText(/当前不会发送微信通知/)).toBeVisible();await page.screenshot({path:out+'/notifications.png',fullPage:true});
 await page.getByRole('button',{name:/运行状态/}).click();await expect(page.getByRole('heading',{name:'近七日运行记录'})).toBeVisible();await expect(page.getByText('等待实际定时执行')).toBeVisible();await page.screenshot({path:out+'/observation.png',fullPage:true});
 await page.getByRole('button',{name:/文章管理/}).click();await page.getByRole('button',{name:/Litmus Edge 集成 MaintainX/}).click();await page.getByRole('button',{name:'原文、版本与候选稿'}).click();
 await expect(page.getByRole('heading',{name:'重新生成候选稿'})).toBeVisible();await page.getByLabel('原文证据').selectOption({index:1});await expect(page.getByRole('link',{name:'查看原文',exact:true})).toBeVisible();await expect(page.locator('.review-source h4')).toBeVisible();
 await page.getByLabel('对照版本').fill('1');await page.getByRole('button',{name:'比较与当前草稿的差异'}).click();await expect(page.getByRole('columnheader',{name:'对照版本',exact:true})).toBeVisible();await page.screenshot({path:out+'/review.png',fullPage:true});
 expect(errors).toEqual([]);
});
