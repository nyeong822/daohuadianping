const {chromium}=require('playwright');
const fs=require('fs'),path=require('path'),assert=require('assert');
(async()=>{
 const browser=await chromium.launch({channel:'msedge',headless:true});
 const context=await browser.newContext({viewport:{width:1440,height:1000},reducedMotion:'reduce'}),page=await context.newPage();
 const errors=[],checks=[];page.on('pageerror',e=>errors.push(e.message));page.on('console',m=>{if(m.type()==='error')errors.push(m.text());});
 const base=process.env.CRM_TEST_URL||'http://127.0.0.1:8780';
 const file=rows=>({name:'企业点评.csv',mimeType:'text/csv',buffer:Buffer.from('\ufeff'+rows.map(row=>row.map(v=>'"'+String(v).replaceAll('"','""')+'"').join(',')).join('\r\n'),'utf8')});
 const headers=['学员编号','作品编号','点评正文','点评来源','原点评时间','核对人'];
 try{
  await page.goto(base+'/crm');await page.getByRole('heading',{name:'作品与点评总表',exact:true}).waitFor();
  assert.equal(await page.locator('.crm-work-table tbody tr').count(),20);
  await page.getByRole('button',{name:'下一页',exact:true}).click();assert((await page.locator('.crm-pagination').textContent()).includes('第 2 /'));checks.push('总表默认入口与20条分页');
  await page.evaluate(()=>{
   CRM.transaction(o=>{
    o.students.push({id:'s-batch-one',name:'批量验收甲',wechat:'甲昵称',group:'验收班A',owner:'甲老师'}, {id:'s-batch-two',name:'批量验收乙',group:'验收班B',owner:'乙老师'});
    for(const [id,sid,title,date] of [['w-batch-one','s-batch-one','河岸课','2026-12-01T09:00'],['w-batch-two','s-batch-one','林木课',''],['w-batch-three','s-batch-two','瀑布课','2026-12-08T12:00'],['w-batch-four','s-batch-one','已发布后又有草稿','2026-12-07T12:00']])o.works.push({id,studentId:sid,title,task:title,source:'crm-intake',receivedLocal:date,sortKey:1e8+o.works.length,image:DB.works.find(w=>w.image).image});
    o.drafts.push({id:'old-published',studentId:'s-batch-one',workId:'w-batch-four',text:'旧已发布点评',source:'enterprise-review',status:'已发送',praiseDims:[],improveDims:[],createdAt:'2026-12-01T10:00:00Z'},
     {id:'new-pending',studentId:'s-batch-one',workId:'w-batch-four',text:'更新稿待审',source:'enterprise-review',status:'待审',praiseDims:[],improveDims:[],createdAt:'2026-12-02T10:00:00Z'});
    for(const [id,due,status] of [['f-overdue','2000-01-01','待联系'],['f-today',CRM.localDay(),'待复练反馈'],['f-done','2000-01-01','已完成']])o.followups.push({id,studentId:'s-batch-one',content:id,action:'核对并跟进',owner:'甲老师',due,status});
   });crmWorkFilter={query:'批量验收甲',status:'全部',group:'全部',owner:'',from:'',to:'',page:1};render();
  });
  assert.equal(await page.locator('.crm-work-table tbody tr').count(),3);
  await page.getByRole('combobox',{name:'筛选作品点评状态',exact:true}).selectOption('草稿待审');assert.equal(await page.locator('.crm-work-table tbody tr').count(),1);checks.push('新增待审覆盖旧发布状态');
  await page.getByRole('button',{name:'清除筛选',exact:true}).click();await page.getByRole('combobox',{name:'筛选班级',exact:true}).selectOption('验收班B');assert.equal(await page.locator('.crm-work-table tbody tr').count(),1);
  await page.getByRole('button',{name:'清除筛选',exact:true}).click();await page.getByRole('textbox',{name:'服务老师筛选',exact:true}).fill('甲老师');await page.getByRole('button',{name:'查询',exact:true}).click();assert.equal(await page.locator('.crm-work-table tbody tr').count(),3);checks.push('学员班级与服务老师筛选');
  await page.getByLabel('收图开始日期',{exact:true}).fill('2026-12-01');await page.getByLabel('收图结束日期',{exact:true}).fill('2026-12-05');await page.getByRole('button',{name:'查询',exact:true}).click();assert.equal(await page.locator('.crm-work-table tbody tr').count(),1);checks.push('日期范围排除未知收图日期');
  await page.getByRole('button',{name:'清除筛选',exact:true}).click();await page.getByRole('searchbox',{name:'搜索作品或学员',exact:true}).fill('w-batch-one');await page.getByRole('button',{name:'查询',exact:true}).click();assert.equal(await page.locator('.crm-work-table tbody tr').count(),1);checks.push('按作品编号搜索');
  const downloadPromise=page.waitForEvent('download');await page.getByRole('button',{name:'导出归属对照表',exact:true}).click();const download=await downloadPromise;const stream=await download.createReadStream();let csv='';for await(const chunk of stream)csv+=chunk.toString();assert(csv.includes('w-batch-one')&&csv.includes('学员编号'));checks.push('归属对照表导出');
  await page.getByRole('button',{name:'批量录入企业点评',exact:true}).click();const modal=page.getByRole('dialog',{name:'批量录入企业点评',exact:true});
  const text='河面已有渐变,请保留\n核对"水纹"后再决定';
  const rows=[headers,['s-batch-one','w-batch-one',text,'企业测试系统','','核对老师'],['s-batch-one','w-batch-one',text,'企业测试系统','','核对老师'],['unknown','w-batch-one','点评','企业','','老师'],['s-batch-two','w-batch-one','点评','企业','','老师'],['s-batch-one','w-batch-two','','企业','','老师'],['s-batch-one','w-batch-two','点评','企业','yesterday','老师']];
  await modal.getByLabel('企业点评CSV文件',{exact:true}).setInputFiles(file(rows));await modal.getByRole('button',{name:'校验并预览',exact:true}).click();await modal.getByText('共 6 条，有效 1 条；无效或重复 5 条。',{exact:true}).waitFor();
  assert.equal(await modal.locator('.crm-import-table tbody tr').count(),6);assert.equal(await modal.locator('.crm-import-table input:enabled').count(),1);checks.push('CSV引号逗号换行保留及逐条预览');checks.push('未知学员跨学员空正文时间和文件内重复拦截');
  await modal.getByRole('checkbox',{name:'选择第2行',exact:true}).check();await modal.getByRole('button',{name:'保存选中项为待审',exact:true}).click();await modal.getByRole('alert').filter({hasText:'请确认选中记录'}).waitFor();checks.push('导入必须明确确认归属');
  await modal.getByRole('checkbox',{name:'确认批量点评归属',exact:true}).check();await modal.getByRole('button',{name:'保存选中项为待审',exact:true}).click();await page.getByRole('heading',{name:'草稿看板',exact:true}).waitFor();
  const saved=await page.evaluate(()=>overlay.drafts.find(d=>d.importBatchId));assert.equal(saved.text,text);assert.equal(saved.status,'待审');assert.equal(saved.originalText,text);assert(saved.importFileName);checks.push('只导入选中有效行并保存待审批次来源');
  const student=await context.newPage();await student.goto(base+'/student');await student.getByRole('textbox',{name:'姓名',exact:true}).fill('批量验收甲');await student.getByRole('button',{name:'进入我的档案',exact:true}).click();await student.locator('.phone').waitFor();assert.equal(await student.evaluate(()=>ZM.allCritiques(DB,overlay,false).some(c=>c.text.includes('核对"水纹"'))),false);checks.push('批量导入不自动发布');
  await page.getByRole('link',{name:'作品与点评总表',exact:true}).click();await page.getByRole('button',{name:'批量录入企业点评',exact:true}).click();const m2=page.getByRole('dialog');await m2.getByLabel('企业点评CSV文件',{exact:true}).setInputFiles(file([headers,rows[1]]));await m2.getByRole('button',{name:'校验并预览',exact:true}).click();await m2.getByText('重复点评，已跳过',{exact:true}).waitFor();assert.equal(await m2.getByRole('button',{name:'保存选中项为待审',exact:true}).isDisabled(),true);checks.push('已入库重复再导入拦截');
  const newRow=['s-batch-one','w-batch-two','新点评待导入','企业测试系统','','核对老师'];
  const previewNew=async()=>{await m2.getByLabel('企业点评CSV文件',{exact:true}).setInputFiles(file([headers,newRow]));await m2.getByRole('button',{name:'校验并预览',exact:true}).click();await m2.getByText('共 1 条，有效 1 条；无效或重复 0 条。',{exact:true}).waitFor();await m2.getByRole('checkbox',{name:'选择第2行',exact:true}).check();await m2.getByRole('checkbox',{name:'确认批量点评归属',exact:true}).check();};
  await previewNew();await m2.getByLabel('企业点评CSV文件',{exact:true}).setInputFiles(file([headers,rows[1]]));assert.equal(await m2.getByRole('button',{name:'保存选中项为待审',exact:true}).isDisabled(),true);checks.push('换文件清空旧预览与选择');
  await previewNew();await page.evaluate(()=>CRM.transaction(o=>o.drafts.push({id:'new-race',studentId:'s-batch-one',workId:'w-batch-two',text:'新点评待导入',source:'enterprise-review',status:'待审',praiseDims:[],improveDims:[]})));
  await m2.getByRole('button',{name:'保存选中项为待审',exact:true}).click();await m2.getByRole('alert').filter({hasText:'记录已变化'}).waitFor();assert.equal(await page.evaluate(()=>overlay.drafts.filter(d=>d.text==='新点评待导入').length),1);checks.push('提交前重新校验防预览后重复');
  await page.evaluate(()=>{CRM.transaction(o=>{o.drafts=o.drafts.filter(d=>d.id!=='new-race');});window.savedSaveOverlay=ZM.saveOverlay;ZM.saveOverlay=()=>false;});
  await m2.getByRole('button',{name:'保存选中项为待审',exact:true}).click();await m2.getByRole('alert').filter({hasText:'保存失败'}).waitFor();assert.equal(await page.evaluate(()=>overlay.drafts.filter(d=>d.text==='新点评待导入').length),0);await page.evaluate(()=>{ZM.saveOverlay=window.savedSaveOverlay;delete window.savedSaveOverlay;});checks.push('批量存储失败不写入部分数据');
  const invalidCalendar=await page.evaluate(()=>CRM.importRows([{'学员编号':'s-batch-one','作品编号':'w-batch-two','点评正文':'日期测试','点评来源':'企业','原点评时间':'2026-02-30','核对人':'老师'}],DB,overlay)[0].problem);assert(invalidCalendar);checks.push('无效日历日期拦截');await m2.getByRole('button',{name:'取消',exact:true}).click();
  await page.getByRole('link',{name:'跟进待办',exact:true}).click();await page.getByText('逾期 1 项 ｜ 今天 1 项 ｜ 未完成 2 项',{exact:true}).waitFor();await page.getByRole('combobox',{name:'筛选到期情况',exact:true}).selectOption('逾期');assert.equal(await page.locator('.crm-task').count(),1);checks.push('北京时间今天与逾期计数不含已完成');
  await page.getByRole('button',{name:'修改计划',exact:true}).click();const edit=page.getByRole('dialog',{name:'修改跟进计划',exact:true});await edit.getByLabel('跟进日期',{exact:true}).fill('2099-01-01');await edit.getByRole('textbox',{name:'下一步行动',exact:true}).fill('改期后核对');await edit.getByRole('button',{name:'保存跟进',exact:true}).click();assert.equal(await page.locator('.crm-task').count(),0);const follow=await page.evaluate(()=>overlay.followups.find(f=>f.id==='f-overdue'));assert.equal(follow.due,'2099-01-01');assert.equal(follow.revisions[0].due,'2000-01-01');checks.push('跟进改期留痕并更新逾期状态');
  await page.getByRole('combobox',{name:'筛选到期情况',exact:true}).selectOption('今天');await page.getByRole('button',{name:'标记完成',exact:true}).click();assert.equal(await page.locator('.crm-task').count(),0);checks.push('今天事项完成后退出未完成列表');
  await page.reload();await page.locator('.crm-band').waitFor();assert.equal(await page.evaluate(()=>overlay.followups.find(f=>f.id==='f-overdue').due),'2099-01-01');assert.equal(await page.evaluate(()=>overlay.drafts.filter(d=>d.importBatchId).length),1);checks.push('新导入与修改刷新持久保留');
  await page.getByRole('link',{name:'作品与点评总表',exact:true}).click();for(const viewport of [{width:1440,height:1000},{width:390,height:844}]){await page.setViewportSize(viewport);await page.getByRole('heading',{name:'作品与点评总表',exact:true}).waitFor();const sizes=await page.evaluate(()=>({w:innerWidth,s:document.documentElement.scrollWidth,images:[...document.querySelectorAll('.crm-thumb')].every(i=>i.complete&&i.naturalWidth>0)}));assert(sizes.s<=sizes.w+1);assert(sizes.images);await page.screenshot({path:path.join(require('os').tmpdir(),'总表预览-'+viewport.width+'.png'),fullPage:true});}checks.push('总表桌面手机图像完整且页面无横向溢出');
  assert.deepEqual(errors,[]);checks.push('无JS或CSP错误');
  fs.writeFileSync(path.join(require('os').tmpdir(),'总表与导入验收结果.json'),JSON.stringify({status:'PASS',count:checks.length,checks,paid_model_calls:0},null,2));console.log(JSON.stringify({status:'PASS',count:checks.length,checks}));
 }finally{await browser.close();}
})().catch(e=>{console.error(e.stack);process.exit(1);});
